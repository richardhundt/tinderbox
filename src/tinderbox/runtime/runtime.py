"""The runtime: the host on a log, and the dispatcher that asks the actors
of its roles.

    runtime = Runtime(log, [refund])
    with runtime.assign("Refund/support", support), runtime.assign("Refund/carrier", carrier):
        await runtime.run()                # asks as the log says, until ``stop``

It keeps nothing.  Each message is in the log, and so is each turn that is
parked: a runtime that is stopped at any moment and made again on the same
log goes on.  An ask that was cut off wrote nothing, and is made again.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import aclosing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict, cast

import flint.document
import flint.verifier.verdict
from flint.ail import Charters
from flint.document import Document, ProtocolDocument
from flint.document.types import Verdict
from flint.model.protocol import Protocol

from tinderbox.actors import PERMANENT, TRANSIENT
from tinderbox.host import Actor, Asked, Dispatcher, Due, Fault, Host, Parked, Registration, RetryPolicy, StateStore, Turn
from firebox import Events, Told
from tinderbox.log import Log
from tinderbox.gate import READ, Scopes
from tinderbox.runtime.acting import LOG, Acting, MayNotAct, Operating
from tinderbox.runtime.consuming import Consumer, TwoConsumers, UnknownConsumer
from tinderbox.runtime.signals import AgentEvent, AskEnded, Asking, TurnParked
from tinderbox.trajectory import TurnName

logger = logging.getLogger(__name__)

IDLE = 0.5
"""How long the runtime waits for an entry before it looks whether it was
asked to stop, in seconds."""


class UnknownRole(LookupError):
    """No protocol of the runtime has that role."""


class SameName(ValueError):
    """Two protocols of the runtime have one name."""


class TwoActors(ValueError):
    """A role was given a second actor."""


class Running(RuntimeError):
    """The runtime runs: it cannot be run a second time, and its actors
    are the ones that it began with."""


def protocol_of(path: str | Path) -> Protocol:
    """The protocol of a document in a file.  flint-lang's loader refuses
    a document unless a verdict in it shows the protocol safe."""
    return flint.document.load(json.loads(Path(path).read_text(encoding="utf-8")))


BUDGET = 3000
"""How many states each search of the verifier may try, for a verdict on a
protocol.  A protocol that this does not show safe may be shown by more."""


class NoSuchProtocol(LookupError):
    """A charter has no protocol of that name, or has several and none
    was named."""


class NotShownSafe(ValueError):
    """The verifier's verdict does not show the protocol safe, within the
    budget that it was given."""


def document_of(charter: str, name: str | None = None, *, budget: int = BUDGET) -> Document:
    """The protocol document of a protocol of the charter text *charter*,
    with the verdict of flint-lang's verifier: what ``protocol_of`` and a
    deployment load.  *name* is the protocol; a charter with one protocol
    needs none.

    A protocol that the verdict does not show safe is ``NotShownSafe``,
    with what the verifier found: it is refused now and not when a
    deployment starts."""
    documents = Charters().documents(charter)
    if name is None and len(documents) != 1:
        raise NoSuchProtocol(f"the charter has {len(documents)} protocols ({', '.join(documents)}): name one")
    name = name if name is not None else next(iter(documents))
    if name not in documents:
        raise NoSuchProtocol(f"the charter has no protocol '{name}': it has {', '.join(documents)}")
    document = ProtocolDocument.from_json(documents[name])
    verdict = flint.verifier.verdict.verdict(document.protocol, max_states=budget)
    if not verdict["safe"]["shown"]:
        raise NotShownSafe(f"the protocol '{name}' is not shown safe with a budget of {budget}: {verdict['safe']['under_lost']}")
    # flint-lang's verdict comes as a plain dict, and is of the form that a document takes.
    return document.with_verdict(cast(Verdict, verdict)).to_json()


class Open(TypedDict):
    """An ask that is open: the role by the name of its protocol and the
    enactment, which together are its lane; which ask of the turn it is;
    when it was begun, in seconds since the epoch; and whether its actor
    has begun.  Until then the ask waits in a listener of ``Asking``."""

    role: str
    keys: dict[str, Any]
    attempt: int
    since: float
    begun: bool


WAITING, WORKING, ENDED = "waiting", "working", "ended"


@dataclass
class _Ask:
    """An ask that is open, and how far it has come: it waits in a
    listener of ``Asking``, its actor works, or it has ended and the
    listeners of ``AskEnded`` are being told."""

    due: Due
    role: str
    since: float
    stage: str = WAITING
    entered: bool = False


_ASK: ContextVar[_Ask | None] = ContextVar("the ask that this task is of", default=None)


class Runtime:
    """The protocols of one deployment, running.

    The host is made here and takes every role of each protocol, so that
    a message from one role to another is delivered here: there is no
    transport between two hosts yet.  ``host`` begins an enactment,
    submits for a role that a person acts as, and receives.

    *state* is where the host keeps the record of each role in each
    enactment.  With none they are kept in the process, and the host reads
    its log from the start; on a state in a file it reads what the log has
    got since.

    From outside, somebody uses the runtime as one role (``acting``) or
    operates it (``operating``), which takes scopes on the runtime's own
    nouns.

    A role is named by its protocol, ``Refund/support``, as the gate names
    it.  ``assign`` gives a role its actor, and ``run`` asks the actors as
    the log says, each ask as a task of its own: the asks of two
    enactments, and of two roles of one enactment, are open at the same
    time, and the runtime has no limit of its own.  ``open`` names the
    asks that are open.  A role with no actor is not asked.  An actor comes and
    goes at any time, also while the runtime runs: one that comes is asked
    each turn that its role is owed, so the order in which the actors
    come does not matter.

    *policy* says which errors of an actor are a failed turn and how such
    a turn is asked again; with none, it is the actors' ``TRANSIENT`` and
    ``PERMANENT`` under the defaults of ``RetryPolicy``.  An error that the
    policy does not name is a fault of the actor's program.  It ends
    ``run``, unless the actor was given with a *fault* to call: then the
    actor is withdrawn, whoever gave it is told, and the runtime runs on.

    ``attach`` names a consumer of the log, the bridge for one, so that an
    operator sees how far it has come.  The runtime asks nothing of it.

    *events* is where the runtime fires its events (``signals``): a turn
    that is parked, what an agent does in a turn, what came of each ask,
    and, as a waterfall, each ask of an actor.  Under the kernel they are
    the kernel's, so that a plugin listens; with none, the runtime has its
    own.

    A subclass can change a step: ``asked`` is what is done with each ask,
    and ``told`` with each parked turn, before its event is fired.
    """

    def __init__(
        self,
        log: Log,
        protocols: Iterable[Protocol],
        *,
        state: StateStore | None = None,
        policy: RetryPolicy | None = None,
        idle: float = IDLE,
        events: Events | None = None,
    ) -> None:
        self.log = log
        self.events = events if events is not None else Events()
        self.policy = policy if policy is not None else RetryPolicy(transient=TRANSIENT, permanent=PERMANENT)
        self.idle = idle
        self.protocols: dict[str, Protocol] = {}
        self._roles: dict[str, tuple[Protocol, str]] = {}
        for protocol in protocols:
            if protocol.name in self.protocols:
                raise SameName(f"two protocols are named '{protocol.name}'")
            self.protocols[protocol.name] = protocol
            for role in protocol.roles:
                self._roles[f"{protocol.name}/{role.name}"] = (protocol, role.name)
        self.host = Host(log, self._roles.values(), state)
        self.dispatcher: Dispatcher | None = None
        """The dispatcher, while the runtime runs."""
        self._names = {protocol.content_hash: name for name, protocol in self.protocols.items()}
        self._actors: dict[str, tuple[Actor, Fault | None]] = {}
        self._consumers: dict[str, Consumer] = {}
        self._task: asyncio.Task[Any] | None = None
        self._stopping = False
        self._cut = False
        self._asking: dict[asyncio.Task[None], _Ask] = {}
        self._fault: Exception | None = None

    # -- the roles ---------------------------------------------------------------------

    def roles(self) -> list[str]:
        """The name of each role, in the order of the protocols."""
        return list(self._roles)

    def role(self, name: str) -> tuple[Protocol, str]:
        """The protocol and the role that *name* names:
        ``Refund/support``."""
        if name not in self._roles:
            raise UnknownRole(f"there is no role '{name}': the roles are {', '.join(self._roles) or 'none'}")
        return self._roles[name]

    def name(self, protocol: str, role: str) -> str:
        """The name of *role* of the protocol with the hash *protocol*, as
        an entry and a parked turn have them."""
        return f"{self._names[protocol]}/{role}"

    # -- somebody from outside ---------------------------------------------------------

    def acting(self, role: str) -> Acting:
        """The runtime, as *role* acts in it.  A role that is no role of a
        protocol here is ``MayNotAct``."""
        if role not in self._roles:
            raise MayNotAct(f"'{role}' is no role of a protocol here, so nobody acts as it")
        return Acting(self, role, *self._roles[role])

    def operating(self, scopes: Scopes) -> Operating:
        """The runtime, as whoever holds *scopes* operates it: each thing
        that it does takes a scope on one of the runtime's own nouns."""
        return Operating(self, scopes)

    def watching(self, role: str, scopes: Scopes) -> Operating | Acting:
        """The runtime, as *role* watches its log: with
        ``runtime.log:read`` among *scopes* every entry, and otherwise as
        a role of a protocol the entries of its own messages (``shows``).
        A role that is both sees every entry; one that is neither is
        ``MayNotAct``."""
        if scopes.allows(READ, LOG):
            return Operating(self, scopes)
        return self.acting(role)

    # -- who acts as a role --------------------------------------------------------------

    @contextmanager
    def assign(self, role: str, actor: Actor, *, fault: Fault | None = None) -> Iterator[None]:
        """Have *actor* act as *role*, until the block is left, also while
        the runtime runs.  An actor that comes while it runs is asked
        each turn that the role is owed then; one that goes is not asked
        again, and a turn of its role is owed until the role has a
        actor.  A second actor for a role is ``TwoActors``.

        With *fault*, an error of the actor that the policy does not
        name does not end ``run``: the actor is withdrawn, *fault* is
        called with the error, and the turn stays owed."""
        protocol, name = self.role(role)
        if not callable(actor):
            raise ValueError(f"the actor of '{role}' is not a function")
        if role in self._actors:
            raise TwoActors(f"'{role}' has an actor already")
        self._actors[role] = (actor, fault)
        if self.dispatcher is not None:
            self.dispatcher.assign(protocol, name, self._asks(role, actor), fault=fault)
        try:
            yield
        finally:
            self._actors.pop(role, None)
            if self.dispatcher is not None:
                self.dispatcher.unassign(protocol, name)

    def assigned(self) -> list[str]:
        """The roles that have an actor."""
        return list(self._actors)

    # -- who consumes the log ----------------------------------------------------------

    @contextmanager
    def attach(self, name: str, consumer: Consumer) -> Iterator[None]:
        """Name *consumer* as a consumer of the log, until the block is
        left: an operator then sees how far it has come, and has it retry
        and rewind.  A second one by a name is ``TwoConsumers``."""
        if name in self._consumers:
            raise TwoConsumers(f"a consumer '{name}' is attached already")
        self._consumers[name] = consumer
        try:
            yield
        finally:
            self._consumers.pop(name, None)

    def consumers(self) -> dict[str, Consumer]:
        """Each consumer that is attached, by its name, in the order in
        which they were attached."""
        return dict(self._consumers)

    def consumer(self, name: str) -> Consumer:
        """The consumer that is attached as *name*."""
        if name not in self._consumers:
            raise UnknownConsumer(f"there is no consumer '{name}': the consumers are {', '.join(self._consumers) or 'none'}")
        return self._consumers[name]

    # -- what an agent does ------------------------------------------------------------

    async def observed(self, turn: Turn, event: Mapping[str, Any]) -> None:
        """Fire ``AgentEvent``: *event*, which an agent did in *turn*.  The
        actor of an agent is handed this."""
        await self._quietly(AgentEvent(turn, event), self.name(turn["protocol"], turn["role"]))

    async def _quietly(self, event: Told, role: str) -> None:
        """Tell each listener of *event*.  What one raises is written to
        the log of the program and goes no further: what is told this way
        is telemetry, and a trajectory that cannot be kept does not fail
        the turn that it is of (decision 0002)."""
        try:
            await self.events.parallel(event)
        except ExceptionGroup as failed:
            for error in failed.exceptions:
                logger.error("a listener of %s failed for %s; the turn goes on", type(event).__name__, role, exc_info=error)

    def turn_name(self, turn: Turn) -> TurnName:
        """What names *turn*: the hash of its protocol, its role, and the
        value of each entry key that its record has, as an ask and a
        parked turn name it."""
        record = turn["record"]
        held = {**record["seed"], **record["entry"]}
        protocol = self.protocols[self._names[turn["protocol"]]]
        return TurnName(turn["protocol"], turn["role"], {key: held[key] for key in sorted(protocol.entry_keys()) if key in held})

    # -- the run -----------------------------------------------------------------------

    async def run(self) -> None:
        """Ask the actors as the log says, until ``stop``: each turn that
        is due is asked in a task of its own."""
        if self.dispatcher is not None:
            raise Running("the runtime runs already")
        registrations: list[Registration] = [(*self._roles[name], self._asks(name, actor)) for name, (actor, _) in self._actors.items()]
        faults = {(self._roles[name][0].name, self._roles[name][1]): fault for name, (_, fault) in self._actors.items() if fault is not None}
        self.dispatcher = dispatcher = Dispatcher(self.host, self.log, registrations, policy=self.policy, escalate=self._told, faults=faults)
        self._task = asyncio.current_task()
        try:
            try:
                while not self._stopping:
                    # The dispatcher ends when no entry comes for ``idle`` seconds and no ask is open, and goes on when it is read again.
                    async with aclosing(dispatcher.due(idle=self.idle)) as turns:
                        async for due in turns:
                            self._begin(dispatcher, due)
                            # The ask begins now, before the next turn is taken.
                            await asyncio.sleep(0)
            except asyncio.CancelledError:
                if not self._cut:
                    raise
                # ``stop``, or an ask that failed with a fault, cut the wait for the next turn.
                if self._task is not None:
                    self._task.uncancel()
            # Each ask whose actor works ends first: its message is in the log, or nothing is.
            while len(self._asking) > 0:
                await asyncio.wait(list(self._asking))
            if self._fault is not None:
                raise self._fault
        finally:
            # The run was cancelled, or it failed: no ask outlives it.
            for task in self._asking:
                task.cancel()
            if len(self._asking) > 0:
                await asyncio.wait(list(self._asking))
            self.dispatcher = None
            self._task = None
            self._fault = None
            self._stopping = self._cut = False

    def stop(self) -> None:
        """Have ``run`` end.  No further turn is taken.  An ask whose
        actor has not begun is cancelled, and its turn is owed: it waited
        in a listener of ``Asking``.  The run ends when each ask whose
        actor works has ended: the message of such an ask is in the log,
        or nothing is."""
        if self._stopping:
            return
        self._stopping = True
        self._cut_short(WAITING)

    def open(self) -> list[Open]:
        """The asks that are open now, in the order in which they
        began."""
        return [
            {"role": ask.role, "keys": dict(self.turn_name(ask.due["turn"]).keys), "attempt": ask.due["attempt"], "since": ask.since, "begun": ask.stage != WAITING}
            for ask in self._asking.values()
        ]

    def _begin(self, dispatcher: Dispatcher, due: Due) -> None:
        """Run the ask of *due* as a task of its own."""
        turn = due["turn"]
        ask = _Ask(due, self.name(turn["protocol"], turn["role"]), time.time())
        task = asyncio.create_task(self._work(dispatcher, ask), name=f"ask {ask.role}")
        self._asking[task] = ask

        def ended(task: asyncio.Task[None]) -> None:
            del self._asking[task]
            if not ask.entered:
                # The task was cancelled before it began, so the dispatcher was not told: the turn is owed.
                dispatcher.dropped(due)

        task.add_done_callback(ended)

    async def _work(self, dispatcher: Dispatcher, ask: _Ask) -> None:
        """One ask: the listeners of ``Asking`` and the actor, what the
        dispatcher does with what the actor gave or raised, and then the
        listeners of ``AskEnded``.  An error that nobody takes ends the
        run."""
        ask.entered = True
        _ASK.set(ask)
        try:
            asked = await dispatcher.answered(ask.due)
            ask.stage = ENDED
            if asked is not None:
                self.asked(asked)
                await self._quietly(AskEnded(asked), ask.role)
        except Exception as error:
            # A fault of the actor's program that nobody takes, what a listener of ``TurnParked`` raised, or an error of ``asked``.
            ask.stage = ENDED
            if self._fault is None:
                self._fault = error
                self._stopping = True
                self._cut_short(WAITING, WORKING)
            else:
                logger.error("the ask of %s failed while the run ends on another error", ask.role, exc_info=error)

    def _cut_short(self, *stages: str) -> None:
        """Cut the wait for the next turn, and cancel each open ask that
        is at one of *stages*.  A cancelled ask's turn is owed: nothing was
        written for it."""
        if self._task is not None and not self._cut:
            self._cut = True
            self._task.cancel()
        for task, ask in self._asking.items():
            if ask.stage in stages:
                task.cancel()

    def _asks(self, role: str, actor: Actor) -> Actor:
        """*actor* of *role*, with each listener of ``Asking`` around it,
        and noted as begun when the listeners have gone on to it.  With no
        listener it is the actor and nothing else."""

        def begun(asking: Asking) -> Any:
            # The ask is the task's own, also when a listener went on from a task that it made.
            ask = _ASK.get()
            if ask is not None:
                ask.stage = WORKING
            return actor(asking.turn)

        async def ask(turn: Turn) -> Any:
            return await self.events.waterfall(Asking(role, turn), begun)

        return ask

    async def _told(self, parked: Parked) -> None:
        """``told``, which a stop does not cut: the log has the turn as
        parked already.  A cancel that comes meanwhile is raised when the
        telling is done."""
        telling = asyncio.ensure_future(self.told(parked))
        try:
            await asyncio.shield(telling)
        except asyncio.CancelledError:
            if not telling.done():
                await asyncio.wait({telling})
            telling.result()  # what a listener raised ends the run
            raise

    def asked(self, asked: Asked) -> None:
        """What is done with each ask of an actor.  Here: a line in the
        log of the program."""
        role, keys = self.name(asked["protocol"], asked["role"]), json.dumps(asked["keys"], ensure_ascii=False)
        if asked["failed"] is not None:
            failed = asked["failed"]
            if failed["kind"] == "fault":
                then = "its actor is withdrawn, and the turn is asked when the role has an actor again"
            else:
                then = "it is parked" if failed["again"] is None else f"it is asked again in {failed['again']:g} seconds"
            logger.warning("%s %s failed at ask %s (%s: %s): %s", role, keys, asked["attempt"], failed["error"], failed["why"], then)
        elif asked["submitted"] is not None:
            outcome = asked["submitted"]["outcome"]
            if outcome["outcome"] == "accepted":
                logger.info("%s %s sent %s", role, keys, outcome.get("message"))
            else:
                logger.warning("%s %s gave what the engine does not accept: %s", role, keys, json.dumps(outcome, ensure_ascii=False))

    async def told(self, parked: Parked) -> None:
        """What is done with each parked turn.  Here: a line in the log of
        the program, and then ``TurnParked`` is fired: each listener is
        told, and what one raises ends the run."""
        logger.error("PARKED %s %s", self.name(parked["protocol"], parked["role"]), json.dumps(parked, ensure_ascii=False))
        await self.events.parallel(TurnParked(parked))

    # -- the operator ------------------------------------------------------------------

    def parked(self) -> list[Parked]:
        """The turns that are parked now, as the log has them."""
        return self.host.parked()

    def release(self, role: str, keys: Mapping[str, Any]) -> bool:
        """Have the parked turn of *role* in the enactment that *keys*
        names asked again, as a turn that did not fail before.  ``False``
        when no such turn is parked.  The host writes it: a runtime that
        does not run now asks the turn when it next runs."""
        protocol, name = self.role(role)
        if self.dispatcher is not None:
            return self.dispatcher.release(protocol.content_hash, name, keys)
        return self.host.release(protocol.content_hash, name, keys) is not None

