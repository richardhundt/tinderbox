"""Core runtime combining a `Host` on a `Log` with a `Dispatcher` for role actors.

    runtime = Runtime(log, [refund])
    with runtime.assign("Refund/support", support), runtime.assign("Refund/carrier", carrier):
        await runtime.run()  # dispatches due turns from the log until stop()

`Runtime` owns no private state: every message and parked turn lives in the
log. Stopping the runtime at any point and recreating it on the same log resumes
cleanly; any interrupted dispatch wrote nothing and is re-dispatched.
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
"""Seconds the runtime waits for log growth before re-checking for shutdown."""


class UnknownRole(LookupError):
    """Raised when a role name does not match any protocol registered on the runtime."""


class SameName(ValueError):
    """Raised when two protocols registered on the runtime share the same name."""


class TwoActors(ValueError):
    """Raised when assigning a second actor to a role that already has one."""


class Running(RuntimeError):
    """Raised when calling `run()` on a runtime that is already running."""


def protocol_of(path: str | Path) -> Protocol:
    """Load a `Protocol` from the JSON protocol document at `path`.

    flint-lang's loader rejects any document without a verifier verdict proving
    the protocol safe.
    """
    return flint.document.load(json.loads(Path(path).read_text(encoding="utf-8")))


BUDGET = 3000
"""Default state budget per verifier search when producing a protocol verdict.

Protocols not proved safe within this budget may still verify with a larger one.
"""


class NoSuchProtocol(LookupError):
    """Raised when a charter lacks the requested protocol, or defines multiple protocols and none was named."""


class NotShownSafe(ValueError):
    """Raised when the verifier cannot prove a protocol safe within the given state budget."""


def document_of(charter: str, name: str | None = None, *, budget: int = BUDGET) -> Document:
    """Compile one protocol from charter text into a verified `Document`.

    The returned document embeds the flint-lang verifier verdict and can be
    loaded by `protocol_of` and deployments.

    Args:
        charter: Raw flint-lang charter source text.
        name: Protocol name within the charter; optional if the charter defines
            only one protocol.
        budget: Maximum states per verifier search.

    Raises:
        NoSuchProtocol: If `name` is missing from `charter` or ambiguous.
        NotShownSafe: If the verifier cannot prove the protocol safe within
            `budget`, surfacing verifier findings early rather than at startup.
    """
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
    """Snapshot of an active actor dispatch.

    Attributes:
        role: Protocol-qualified role name (combined with `keys` to form the
            dispatch's lane).
        keys: Enactment entry keys.
        attempt: 1-based attempt number for this turn.
        since: Dispatch start time as epoch seconds.
        begun: `True` once the actor itself has started; `False` while waiting
            in an `Asking` listener.
    """

    role: str
    keys: dict[str, Any]
    attempt: int
    since: float
    begun: bool


WAITING, WORKING, ENDED = "waiting", "working", "ended"


@dataclass
class _Ask:
    """Internal tracking state for an active dispatch across its lifecycle stages.

    Stages transition from `WAITING` (in `Asking` listeners) to `WORKING`
    (inside the actor) to `ENDED` (notifying `AskEnded` listeners).
    """

    due: Due
    role: str
    since: float
    stage: str = WAITING
    entered: bool = False


_ASK: ContextVar[_Ask | None] = ContextVar("the ask that this task is of", default=None)


class Runtime:
    """Coordinates protocol execution for a single deployment over a durable log.

    Mounts a `Host` registering every role of every protocol so inter-role
    messages are delivered locally (there is no inter-host transport yet).
    Callers may use `host` directly to initiate enactments, submit messages for
    human roles, and receive messages; external callers typically use `acting()`
    (single role) or `operating()` (scope-checked operator).

    Roles use protocol-qualified names (e.g., `Refund/support`), matching the
    gate. `assign()` binds an actor to a role and `run()` dispatches due turns
    from the log, each in its own asyncio task—allowing concurrent dispatches
    across enactments and across roles within an enactment with no built-in
    concurrency limit (`open()` lists active dispatches). Roles without an
    actor are skipped. Actors can be assigned and withdrawn dynamically, even
    while the runtime is running; newly assigned actors receive all currently
    pending turns for their role, so assignment order does not matter.

    `attach()` registers named log consumers (such as the bridge) so operators
    can inspect and control them; the runtime does not drive consumers itself.

    Args:
        log: Durable log backing the host.
        protocols: Protocols to execute; duplicate protocol names raise `SameName`.
        state: Per-role enactment state store. If `None`, records are held in
            memory and the log is replayed from the start. With a file-backed
            store, the host replays only entries received since the last write.
        policy: `RetryPolicy` classifying actor errors and retry backoff. If
            `None`, uses `TRANSIENT` and `PERMANENT` with `RetryPolicy`
            defaults. Errors outside `policy` fault the actor and terminate
            `run()`, unless the actor was assigned with a `fault` callback (in
            which case the runtime withdraws the actor, calls `fault`, and keeps
            running).
        idle: Seconds to wait for log growth before checking for shutdown.
        events: `firebox.Events` bus for runtime signals (`TurnParked`,
            `AgentEvent`, `AskEnded`, and the `Asking` waterfall). Under the
            kernel, this is the kernel's event bus so plugins can listen. If
            `None`, a private `Events` instance is created.

    Subclass hooks:
        - `asked(asked)`: invoked for each completed dispatch before `AskEnded` fires.
        - `told(parked)`: invoked for each parked turn before `TurnParked` fires.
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
        """Active `Dispatcher` while the runtime is running, or `None` when stopped."""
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
        """Return all protocol-qualified role names in protocol registration order."""
        return list(self._roles)

    def role(self, name: str) -> tuple[Protocol, str]:
        """Resolve a protocol-qualified role name (e.g., `Refund/support`) to `(Protocol, role_name)`.

        Raises:
            UnknownRole: If `name` does not match any registered role.
        """
        if name not in self._roles:
            raise UnknownRole(f"there is no role '{name}': the roles are {', '.join(self._roles) or 'none'}")
        return self._roles[name]

    def name(self, protocol: str, role: str) -> str:
        """Format a `(protocol_hash, role)` pair into its protocol-qualified name (e.g., `Refund/support`).

        Log entries and parked turns identify roles by protocol hash and local role name.
        """
        return f"{self._names[protocol]}/{role}"

    # -- somebody from outside ---------------------------------------------------------

    def acting(self, role: str) -> Acting:
        """Return an `Acting` facade scoped to `role`.

        Raises:
            MayNotAct: If `role` is not a role of any protocol in this runtime.
        """
        if role not in self._roles:
            raise MayNotAct(f"'{role}' is no role of a protocol here, so nobody acts as it")
        return Acting(self, role, *self._roles[role])

    def operating(self, scopes: Scopes) -> Operating:
        """Return an `Operating` facade bound to `scopes` (each operation checks a runtime noun scope)."""
        return Operating(self, scopes)

    def watching(self, role: str, scopes: Scopes) -> Operating | Acting:
        """Return a log-watching facade (`Operating` or `Acting`) for `role` and `scopes`.

        If `scopes` grants `runtime.log:read`, returns `Operating` (full log
        visibility, even if `role` is also a protocol role). Otherwise returns
        `Acting` for `role` (visible entries determined by `Acting.shows`).

        Raises:
            MayNotAct: If `scopes` lacks `runtime.log:read` and `role` is not a
                protocol role.
        """
        if scopes.allows(READ, LOG):
            return Operating(self, scopes)
        return self.acting(role)

    # -- who acts as a role --------------------------------------------------------------

    @contextmanager
    def assign(self, role: str, actor: Actor, *, fault: Fault | None = None) -> Iterator[None]:
        """Bind `actor` to `role` for the duration of the context manager.

        May be entered and exited while the runtime is running. A newly assigned
        actor is dispatched immediately for all pending turns of `role`; once
        withdrawn, no further dispatches occur and pending turns wait until
        another actor is assigned.

        Args:
            role: Protocol-qualified role name.
            actor: Callable invoked for each due turn.
            fault: Optional callback for unclassified actor exceptions. If
                provided, such errors do not terminate `run()`; instead, the
                runtime withdraws the actor, invokes `fault(error)`, and leaves
                the turn pending.

        Raises:
            UnknownRole: If `role` is not registered on the runtime.
            ValueError: If `actor` is not callable.
            TwoActors: If `role` already has an assigned actor.
        """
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
        """Return the protocol-qualified names of roles with an assigned actor."""
        return list(self._actors)

    # -- who consumes the log ----------------------------------------------------------

    @contextmanager
    def attach(self, name: str, consumer: Consumer) -> Iterator[None]:
        """Register `consumer` under `name` for the duration of the context manager.

        Exposes the consumer to operators for position inspection, retry, and
        rewind.

        Raises:
            TwoConsumers: If another consumer is already attached under `name`.
        """
        if name in self._consumers:
            raise TwoConsumers(f"a consumer '{name}' is attached already")
        self._consumers[name] = consumer
        try:
            yield
        finally:
            self._consumers.pop(name, None)

    def consumers(self) -> dict[str, Consumer]:
        """Return attached consumers keyed by name in attachment order."""
        return dict(self._consumers)

    def consumer(self, name: str) -> Consumer:
        """Return the consumer attached under `name`, or raise `UnknownConsumer`."""
        if name not in self._consumers:
            raise UnknownConsumer(f"there is no consumer '{name}': the consumers are {', '.join(self._consumers) or 'none'}")
        return self._consumers[name]

    # -- what an agent does ------------------------------------------------------------

    async def observed(self, turn: Turn, event: Mapping[str, Any]) -> None:
        """Emit `AgentEvent` for an agent's activity during `turn`; passed as an agent actor's `observe` callback."""
        await self._quietly(AgentEvent(turn, event), self.name(turn["protocol"], turn["role"]))

    async def _quietly(self, event: Told, role: str) -> None:
        """Emit telemetry event `event` in parallel, logging listener errors without propagating them.

        Trajectory and telemetry failures must never fail a protocol turn
        (decision 0002).
        """
        try:
            await self.events.parallel(event)
        except ExceptionGroup as failed:
            for error in failed.exceptions:
                logger.error("a listener of %s failed for %s; the turn goes on", type(event).__name__, role, exc_info=error)

    def turn_name(self, turn: Turn) -> TurnName:
        """Return the canonical `TurnName` (protocol hash, role, and present entry keys) for `turn`."""
        record = turn["record"]
        held = {**record["seed"], **record["entry"]}
        protocol = self.protocols[self._names[turn["protocol"]]]
        return TurnName(turn["protocol"], turn["role"], {key: held[key] for key in sorted(protocol.entry_keys()) if key in held})

    # -- the run -----------------------------------------------------------------------

    async def run(self) -> None:
        """Run the dispatcher loop until `stop()`, executing each due turn in its own task.

        Raises:
            Running: If the runtime is already running.
        """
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
        """Request graceful shutdown of `run()`.

        Stops accepting new turns and cancels dispatches still waiting in
        `Asking` listeners (leaving their turns pending). Waits for dispatches
        whose actors have already begun to finish so each either writes its
        message or leaves the log untouched.
        """
        if self._stopping:
            return
        self._stopping = True
        self._cut_short(WAITING)

    def open(self) -> list[Open]:
        """Return active dispatches in the order they started."""
        return [
            {"role": ask.role, "keys": dict(self.turn_name(ask.due["turn"]).keys), "attempt": ask.due["attempt"], "since": ask.since, "begun": ask.stage != WAITING}
            for ask in self._asking.values()
        ]

    def _begin(self, dispatcher: Dispatcher, due: Due) -> None:
        """Spawn an asyncio task to execute the dispatch for `due`."""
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
        """Execute one dispatch: `Asking` waterfall and actor call, dispatcher outcome handling, and `AskEnded` notification.

        Any unhandled error triggers shutdown of `run()`.
        """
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
        """Interrupt the idle wait for the next turn and cancel active dispatches in `stages`.

        Cancelled dispatches wrote nothing, so their turns remain pending.
        """
        if self._task is not None and not self._cut:
            self._cut = True
            self._task.cancel()
        for task, ask in self._asking.items():
            if ask.stage in stages:
                task.cancel()

    def _asks(self, role: str, actor: Actor) -> Actor:
        """Wrap `actor` for `role` in the `Asking` waterfall, marking the dispatch `WORKING` once `next` reaches `actor`.

        With no listeners, simply invokes `actor`.
        """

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
        """Invoke `told(parked)` shielded from cancellation because the parked turn is already committed to the log.

        Any cancellation arriving during `told` is re-raised after it completes.
        """
        telling = asyncio.ensure_future(self.told(parked))
        try:
            await asyncio.shield(telling)
        except asyncio.CancelledError:
            if not telling.done():
                await asyncio.wait({telling})
            telling.result()  # what a listener raised ends the run
            raise

    def asked(self, asked: Asked) -> None:
        """Handle each completed actor dispatch; logs the outcome to the application logger by default."""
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
        """Handle each parked turn; logs an error and emits `TurnParked` in parallel by default.

        Exceptions raised by `TurnParked` listeners propagate and terminate `run()`.
        """
        logger.error("PARKED %s %s", self.name(parked["protocol"], parked["role"]), json.dumps(parked, ensure_ascii=False))
        await self.events.parallel(TurnParked(parked))

    # -- the operator ------------------------------------------------------------------

    def parked(self) -> list[Parked]:
        """Return currently parked turns recorded in the host log."""
        return self.host.parked()

    def release(self, role: str, keys: Mapping[str, Any]) -> bool:
        """Release the parked turn for `role` in enactment `keys` for fresh re-dispatch.

        Writes the release to the log via the host, so a stopped runtime will
        dispatch the turn on next startup.

        Returns:
            `True` if a matching parked turn was released, `False` otherwise.

        Raises:
            UnknownRole: If `role` is not registered on the runtime.
        """
        protocol, name = self.role(role)
        if self.dispatcher is not None:
            return self.dispatcher.release(protocol.content_hash, name, keys)
        return self.host.release(protocol.content_hash, name, keys) is not None

