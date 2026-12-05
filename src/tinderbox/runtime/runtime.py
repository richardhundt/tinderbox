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
from tinderbox.host import Asked, Dispatcher, Fault, Filler, Host, Parked, Registration, RetryPolicy, StateStore, Turn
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
    the log says.  A role with no filler is not asked.  A filler comes and
    goes at any time, also while the runtime runs: one that comes is asked
    each turn that its role is owed, so the order in which the fillers
    come does not matter.

    *policy* says which errors of a filler are a failed turn and how such
    a turn is asked again; with none, it is the fillers' ``TRANSIENT`` and
    ``PERMANENT`` under the defaults of ``RetryPolicy``.  An error that the
    policy does not name is a fault of the filler's program.  It ends
    ``run``, unless the filler was given with a *fault* to call: then the
    filler is withdrawn, whoever gave it is told, and the runtime runs on.

    ``attach`` names a consumer of the log, the bridge for one, so that an
    operator sees how far it has come.  The runtime asks nothing of it.

    *events* is where the runtime fires its events (``signals``): a turn
    that is parked, what an agent does in a turn, what came of each ask,
    and, as a waterfall, each ask of a filler.  Under the kernel they are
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
        self._fillers: dict[str, tuple[Filler, Fault | None]] = {}
        self._consumers: dict[str, Consumer] = {}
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

    # -- who fills a role --------------------------------------------------------------

    @contextmanager
    def fill(self, role: str, filler: Filler, *, fault: Fault | None = None) -> Iterator[None]:
        """Have *filler* fill *role*, until the block is left, also while
        the runtime runs.  A filler that comes while it runs is asked
        each turn that the role is owed then; one that goes is not asked
        again, and a turn of its role is owed until the role has a
        filler.  A second filler for a role is ``TwoFillers``.

        With *fault*, an error of the filler that the policy does not
        name does not end ``run``: the filler is withdrawn, *fault* is
        called with the error, and the turn stays owed."""
        protocol, name = self.role(role)
        if not callable(filler):
            raise ValueError(f"the filler of '{role}' is not a function")
        if role in self._fillers:
            raise TwoFillers(f"'{role}' has a filler already")
        self._fillers[role] = (filler, fault)
        if self.dispatcher is not None:
            self.dispatcher.fill(protocol, name, self._asks(role, filler), fault=fault)
        try:
            yield
        finally:
            self._fillers.pop(role, None)
            if self.dispatcher is not None:
                self.dispatcher.unfill(protocol, name)

    def filled(self) -> list[str]:
        """The roles that have a filler."""
        return list(self._fillers)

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
        filler of an agent is handed this."""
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
        """Ask the fillers as the log says, until ``stop``."""
        if self.dispatcher is not None:
            raise Running("the runtime runs already")
        registrations: list[Registration] = [(*self._roles[name], self._asks(name, filler)) for name, (filler, _) in self._fillers.items()]
        faults = {(self._roles[name][0].name, self._roles[name][1]): fault for name, (_, fault) in self._fillers.items() if fault is not None}
        self.dispatcher = dispatcher = Dispatcher(self.host, self.log, registrations, policy=self.policy, escalate=self._told, faults=faults)
        self._task = asyncio.current_task()
        try:
            while not self._stopping:
                # The dispatcher ends when no entry comes for ``idle`` seconds, and goes on when it is run again.
                async with aclosing(dispatcher.run(idle=self.idle)) as asks:
                    async for asked in asks:
                        self.asked(asked)
                        await self._quietly(AskEnded(asked), self.name(asked["protocol"], asked["role"]))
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

    def _asks(self, role: str, filler: Filler) -> Filler:
        """*filler* of *role*, noted as being asked while it is, and with
        each listener of ``Asking`` around it.  With no listener it is the
        filler and nothing else."""

        async def ask(turn: Turn) -> Any:
            self._busy = True
            try:
                return await self.events.waterfall(Asking(role, turn), lambda asking: filler(asking.turn))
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
            if failed["kind"] == "fault":
                then = "its filler is withdrawn, and the turn is asked when the role has a filler again"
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

