"""The runtime: the host on a log, and the dispatcher that asks the fillers
of its roles.

    runtime = Runtime(log, [refund])
    with runtime.fill("Refund/support", support), runtime.fill("Refund/carrier", carrier):
        await runtime.run()                # asks as the log says, until ``stop``

It keeps nothing.  Each message is in the log, and so is each turn that is
parked: a runtime that is stopped at any moment and made again on the same
log goes on.  An ask that was cut off wrote nothing, and is made again.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import Iterable, Iterator, Mapping
from contextlib import aclosing, contextmanager
from pathlib import Path
from typing import Any, cast

import flint.document
import flint.verifier.verdict
from flint.ail import Charters
from flint.document import Document, ProtocolDocument
from flint.document.types import Verdict
from flint.model.protocol import Protocol

from tinderbox.fillers import PERMANENT, TRANSIENT
from tinderbox.host import Asked, Dispatcher, Escalate, Filler, Host, Parked, Registration, RetryPolicy, StateStore, Turn
from tinderbox.log import Log
from tinderbox.gate import READ, Scopes
from tinderbox.runtime.acting import LOG, Acting, MayNotAct, Operating
from tinderbox.runtime.consuming import Consumer, TwoConsumers, UnknownConsumer
from tinderbox.runtime.observing import Observer
from tinderbox.trajectory import TurnName

logger = logging.getLogger(__name__)

IDLE = 0.5
"""How long the runtime waits for an entry before it looks whether it was
asked to stop, in seconds."""


class UnknownRole(LookupError):
    """No protocol of the runtime has that role."""


class SameName(ValueError):
    """Two protocols of the runtime have one name."""


class TwoFillers(ValueError):
    """A role was given a second filler."""


class Running(RuntimeError):
    """The runtime runs: it cannot be run a second time, and its fillers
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


class Runtime:
    """The protocols of one deployment, running.

    The host is made here and takes every role of each protocol, so that
    a message from one role to another is delivered here: there is no
    transport between two hosts yet.  ``host`` begins an enactment,
    submits for a role that a person fills, and receives.

    *state* is where the host keeps the record of each role in each
    enactment.  With none they are kept in the process, and the host reads
    its log from the start; on a state in a file it reads what the log has
    got since.

    From outside, somebody uses the runtime as one role (``acting``) or
    operates it (``operating``), which takes scopes on the runtime's own
    nouns.

    A role is named by its protocol, ``Refund/support``, as the gate names
    it.  ``fill`` gives a role its filler, and ``run`` asks the fillers as
    the log says.  A role with no filler is not asked.

    *policy* says which errors of a filler are a failed turn and how such
    a turn is asked again; with none, it is the fillers' ``TRANSIENT`` and
    ``PERMANENT`` under the defaults of ``RetryPolicy``.  An error that the
    policy does not name is a fault of the program, and it ends ``run``.

    ``attach`` names a consumer of the log, the bridge for one, so that an
    operator sees how far it has come.  The runtime asks nothing of it.

    ``observe`` names who is told what the agents do in a turn and what
    came of each ask: the recorder of trajectories, for one.  An observer
    that fails fails no turn.

    A subclass can change a step: ``asked`` is what is done with each ask,
    and ``told`` with each parked turn.
    """

    def __init__(
        self,
        log: Log,
        protocols: Iterable[Protocol],
        *,
        state: StateStore | None = None,
        policy: RetryPolicy | None = None,
        idle: float = IDLE,
    ) -> None:
        self.log = log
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
        self._fillers: dict[str, Filler] = {}
        self._tellers: list[Escalate] = []
        self._consumers: dict[str, Consumer] = {}
        self._observers: list[Observer] = []
        self._task: asyncio.Task[Any] | None = None
        self._stopping = False
        self._busy = False
        self._cut = False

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

    # -- who fills a role, and who is told ---------------------------------------------

    @contextmanager
    def fill(self, role: str, filler: Filler) -> Iterator[None]:
        """Have *filler* fill *role*, until the block is left.  A runtime
        that runs has the fillers that it began with: one more is
        ``Running``, and one that is taken away is asked until the run
        ends."""
        self.role(role)
        if not callable(filler):
            raise ValueError(f"the filler of '{role}' is not a function")
        if self.dispatcher is not None:
            raise Running(f"the runtime runs: '{role}' cannot be given a filler now")
        if role in self._fillers:
            raise TwoFillers(f"'{role}' has a filler already")
        self._fillers[role] = filler
        try:
            yield
        finally:
            self._fillers.pop(role, None)

    def filled(self) -> list[str]:
        """The roles that have a filler."""
        return list(self._fillers)

    @contextmanager
    def tell(self, escalate: Escalate) -> Iterator[None]:
        """Have *escalate* called for each turn that is parked, until the
        block is left.  It is called when the turn is parked, and again
        when a run begins on a log in which the turn is parked."""
        self._tellers.append(escalate)
        try:
            yield
        finally:
            self._tellers.remove(escalate)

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

    # -- who observes ------------------------------------------------------------------

    @contextmanager
    def observe(self, observer: Observer) -> Iterator[None]:
        """Have *observer* told what the agents do and what came of each
        ask, until the block is left."""
        self._observers.append(observer)
        try:
            yield
        finally:
            self._observers.remove(observer)

    def observed(self, turn: Turn, event: Mapping[str, Any]) -> None:
        """Tell each observer of *event*, which an agent did in *turn*.
        The filler of an agent is handed this.  What an observer raises is
        written to the log of the program and goes no further: a
        trajectory that cannot be kept does not fail the turn that it is
        of (decision 0002)."""
        for observer in list(self._observers):
            try:
                observer.event(turn, event)
            except Exception:
                logger.exception("an observer could not take an event of %s; the turn goes on", self.name(turn["protocol"], turn["role"]))

    def _ended(self, asked: Asked) -> None:
        for observer in list(self._observers):
            try:
                observer.ended(asked)
            except Exception:
                logger.exception("an observer could not take the end of an ask of %s", self.name(asked["protocol"], asked["role"]))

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
        """Ask the fillers as the log says, until ``stop``."""
        if self.dispatcher is not None:
            raise Running("the runtime runs already")
        registrations: list[Registration] = [(*self._roles[name], self._asks(filler)) for name, filler in self._fillers.items()]
        self.dispatcher = dispatcher = Dispatcher(self.host, self.log, registrations, policy=self.policy, escalate=self._told)
        self._task = asyncio.current_task()
        try:
            while not self._stopping:
                # The dispatcher ends when no entry comes for ``idle`` seconds, and goes on when it is run again.
                async with aclosing(dispatcher.run(idle=self.idle)) as asks:
                    async for asked in asks:
                        self.asked(asked)
                        self._ended(asked)
                        if self._stopping:
                            break
        except asyncio.CancelledError:
            if not self._cut:
                raise
            # ``stop`` cut a wait in which no filler was being asked.
            if self._task is not None:
                self._task.uncancel()
        finally:
            self.dispatcher = None
            self._task = None
            self._stopping = self._cut = False

    def stop(self) -> None:
        """Have ``run`` end.  While a filler is being asked, or the operator
        is being told of a parked turn, the run ends when that is done: the
        message of the ask is in the log, or nothing is.  Otherwise it ends
        at once."""
        self._stopping = True
        if self._task is not None and not self._busy:
            self._cut = True
            self._task.cancel()

    def _asks(self, filler: Filler) -> Filler:
        """*filler*, noted as being asked while it is."""

        async def ask(turn: Turn) -> Any:
            self._busy = True
            try:
                given = filler(turn)
                return await given if inspect.isawaitable(given) else given
            finally:
                self._busy = False

        return ask

    async def _told(self, parked: Parked) -> None:
        """``told``, noted as under way while it is: a stop does not cut
        the telling of a turn that the log has as parked already."""
        self._busy = True
        try:
            await self.told(parked)
        finally:
            self._busy = False

    def asked(self, asked: Asked) -> None:
        """What is done with each ask of a filler.  Here: a line in the
        log of the program."""
        role, keys = self.name(asked["protocol"], asked["role"]), json.dumps(asked["keys"], ensure_ascii=False)
        if asked["failed"] is not None:
            failed = asked["failed"]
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
        the program, and then each function that ``tell`` was given."""
        logger.error("PARKED %s %s", self.name(parked["protocol"], parked["role"]), json.dumps(parked, ensure_ascii=False))
        for tell in list(self._tellers):
            done = tell(parked)
            if inspect.isawaitable(done):
                await done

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

