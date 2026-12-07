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

import charter.protocol
from charter.ail import Charters
from charter.protocol import Document, ProtocolDocument
from charter.protocol.types import Verdict
from charter.model.protocol import Protocol
from charter.verifier.verdict import verdict as compute_verdict

from tinderbox.actors import PERMANENT, TRANSIENT
from tinderbox.host import Actor, Dispatcher, DispatchResult, Fault, Host, Parked, PendingDispatch, Registration, RetryPolicy, StateStore, Turn
from firebox import Events, Told
from tinderbox.log import Log
from tinderbox.gate import READ, Scopes
from tinderbox.runtime.acting import LOG, MultiRoleWatcher, OperatorClient, RoleClient, UnauthorizedRoleError
from tinderbox.runtime.consuming import Consumer, DuplicateConsumerError, UnknownConsumerError
from tinderbox.runtime.signals import AgentEvent, DispatchFinished, Dispatching, TurnParked
from tinderbox.trajectory import TurnName

logger = logging.getLogger(__name__)

IDLE = 0.5
"""Seconds the runtime waits for log growth before re-checking for shutdown."""


class UnknownRoleError(LookupError):
    """Raised when a role name does not match any protocol registered on the runtime."""


class DuplicateProtocolError(ValueError):
    """Raised when two protocols registered on the runtime share the same name."""


class DuplicateActorError(ValueError):
    """Raised when assigning a second actor to a role that already has one."""


class AlreadyRunningError(RuntimeError):
    """Raised when calling `run()` on a runtime that is already running."""


def load_protocol(path: str | Path) -> Protocol:
    """Load a `Protocol` from the JSON protocol document at `path`.

    charter's loader rejects any document without a verifier verdict proving
    the protocol safe.
    """
    return charter.protocol.load(json.loads(Path(path).read_text(encoding="utf-8")))


BUDGET = 3000
"""Default state budget per verifier search when producing a protocol verdict.

Protocols not proved safe within this budget may still verify with a larger one.
"""


class ProtocolNotFoundError(LookupError):
    """Raised when a charter lacks the requested protocol, or defines multiple protocols and none was named."""


class UnsafeProtocolError(ValueError):
    """Raised when the verifier cannot prove a protocol safe within the given state budget."""


def compile_protocol(charter: str, name: str | None = None, *, budget: int = BUDGET) -> Document:
    """Compile one protocol from charter text into a verified `Document`.

    The returned document embeds the charter verifier verdict and can be
    loaded by `load_protocol` and deployments.

    Args:
        charter: Raw charter source text.
        name: Protocol name within the charter; optional if the charter defines
            only one protocol.
        budget: Maximum states per verifier search.

    Raises:
        ProtocolNotFoundError: If `name` is missing from `charter` or ambiguous.
        UnsafeProtocolError: If the verifier cannot prove the protocol safe within
            `budget`, surfacing verifier findings early rather than at startup.
    """
    documents = Charters().documents(charter)
    if name is None and len(documents) != 1:
        raise ProtocolNotFoundError(f"the charter has {len(documents)} protocols ({', '.join(documents)}): name one")
    name = name if name is not None else next(iter(documents))
    if name not in documents:
        raise ProtocolNotFoundError(f"the charter has no protocol '{name}': it has {', '.join(documents)}")
    document = ProtocolDocument.from_json(documents[name])
    verdict = compute_verdict(document.protocol, max_states=budget)
    if not verdict["safe"]["shown"]:
        raise UnsafeProtocolError(f"the protocol '{name}' is not shown safe with a budget of {budget}: {verdict['safe']['under_lost']}")
    # charter returns the verdict as a plain dict conforming to the Verdict TypedDict.
    return document.with_verdict(cast(Verdict, verdict)).to_json()


class ActiveDispatch(TypedDict):
    """Snapshot of an active actor dispatch.

    Attributes:
        role: Protocol-qualified role name (combined with `keys` to identify the
            turn).
        keys: Enactment entry keys.
        attempt: 1-based attempt number for this turn.
        since: Dispatch start time as epoch seconds.
        begun: `True` once the actor itself has started; `False` while waiting
            in a `Dispatching` listener.
    """

    role: str
    keys: dict[str, Any]
    attempt: int
    since: float
    begun: bool


WAITING, WORKING, ENDED = "waiting", "working", "ended"


@dataclass
class _ActiveDispatch:
    """Internal tracking state for an active dispatch across its lifecycle stages.

    Stages transition from `WAITING` (in `Dispatching` listeners) to `WORKING`
    (inside the actor) to `ENDED` (notifying `DispatchFinished` listeners).
    """

    due: PendingDispatch
    role: str
    since: float
    stage: str = WAITING
    entered: bool = False


_ACTIVE_DISPATCH: ContextVar[_ActiveDispatch | None] = ContextVar("active_dispatch", default=None)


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
    concurrency limit (`active_dispatches()` lists active dispatches). Roles without an
    actor are skipped. Actors can be assigned and withdrawn dynamically, even
    while the runtime is running; newly assigned actors receive all currently
    pending turns for their role, so assignment order does not matter.

    `attach()` registers named log consumers (such as the bridge) so operators
    can inspect and control them; the runtime does not drive consumers itself.

    Args:
        log: Durable log backing the host.
        protocols: Protocols to execute; duplicate protocol names raise `DuplicateProtocolError`.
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
            `AgentEvent`, `DispatchFinished`, and the `Dispatching` waterfall).
            Under the kernel, this is the kernel's event bus so plugins can
            listen. If `None`, a private `Events` instance is created.

    Subclass hooks:
        - `on_dispatch(result)`: invoked for each completed dispatch before `DispatchFinished` fires.
        - `on_parked(parked)`: invoked for each parked turn before `TurnParked` fires.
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
                raise DuplicateProtocolError(f"two protocols are named '{protocol.name}'")
            self.protocols[protocol.name] = protocol
            for role in protocol.roles:
                self._roles[f"{protocol.name}/{role.name}"] = (protocol, role.name)
        self.host = Host(log, self._roles.values(), state)
        self.dispatcher: Dispatcher | None = None
        """Active `Dispatcher` while the runtime is running, or `None` when stopped."""
        self._all_protocols: dict[str, Protocol] = self.host.protocols
        self._names: dict[str, str] = {h: p.name for h, p in self._all_protocols.items()}
        self._versions: dict[str, list[Protocol]] = {name: [proto] for name, proto in self.protocols.items()}
        self._role_versions: dict[str, list[tuple[Protocol, str]]] = {name: [pair] for name, pair in self._roles.items()}
        self._active_roles: set[str] = set(self._roles)
        for proto_hash, proto in self._all_protocols.items():
            if proto_hash in self.host.draining_protocols:
                self._versions.setdefault(proto.name, []).append(proto)
                for role in proto.roles:
                    qualified = f"{proto.name}/{role.name}"
                    self._role_versions.setdefault(qualified, []).append((proto, role.name))
                    if qualified not in self._roles:
                        self._roles[qualified] = (proto, role.name)
        self._actors: dict[tuple[str, str], tuple[str, Protocol, Actor, Fault | None]] = {}
        self._consumers: dict[str, Consumer] = {}
        self._task: asyncio.Task[Any] | None = None
        self._stopping = False
        self._cut = False
        self._active: dict[asyncio.Task[None], _ActiveDispatch] = {}
        self._fault: Exception | None = None

    # -- roles & protocol versions -----------------------------------------------------

    def all_protocols(self) -> dict[str, Protocol]:
        """Return all hosted protocols (active and draining), keyed by content hash."""
        return dict(self._all_protocols)

    def draining(self) -> dict[str, Protocol]:
        """Return historical protocol versions recovered from the log for draining, keyed by content hash."""
        return {h: p for h, p in self._all_protocols.items() if h in self.host.draining_protocols}

    def versions(self, name: str) -> list[Protocol]:
        """Return all hosted versions of protocol `name` (active first, then draining)."""
        return list(self._versions.get(name, ()))

    def protocol_name(self, protocol: str) -> str | None:
        """Return the human protocol name for content hash `protocol`, or `None` if unknown."""
        return self._names.get(protocol)

    def roles(self) -> list[str]:
        """Return all protocol-qualified role names in protocol registration order."""
        return list(self._roles)

    def role(self, name: str) -> tuple[Protocol, str]:
        """Resolve a protocol-qualified role name (e.g., `Refund/support`) to `(Protocol, role_name)`.

        Returns the active protocol version if present, or a draining version if
        the role only exists on a historical version.

        Raises:
            UnknownRoleError: If `name` does not match any registered role.
        """
        if name not in self._roles:
            raise UnknownRoleError(f"there is no role '{name}': the roles are {', '.join(self._roles) or 'none'}")
        return self._roles[name]

    def role_versions(self, name: str) -> list[tuple[Protocol, str]]:
        """Return all `(Protocol, role_name)` pairs for `name` (active first, then draining).

        Raises:
            UnknownRoleError: If `name` does not match any registered role.
        """
        if name not in self._role_versions:
            raise UnknownRoleError(f"there is no role '{name}': the roles are {', '.join(self._roles) or 'none'}")
        return list(self._role_versions[name])

    def name(self, protocol: str, role: str) -> str:
        """Format a `(protocol_hash, role)` pair into its protocol-qualified name (e.g., `Refund/support`).

        Log entries and parked turns identify roles by protocol hash and local role name.
        """
        return f"{self._names[protocol]}/{role}"

    # -- external clients --------------------------------------------------------------

    def acting(self, role: str) -> RoleClient:
        """Return a `RoleClient` facade scoped to `role` across its active and draining versions.

        Raises:
            UnauthorizedRoleError: If `role` is not a role of any protocol in this runtime.
        """
        if role not in self._roles:
            raise UnauthorizedRoleError(f"'{role}' is no role of a protocol here, so nobody acts as it")
        primary, local = self._roles[role]
        versions = tuple(proto for proto, _ in self._role_versions[role])
        return RoleClient(self, role, primary, local, versions=versions, active=role in self._active_roles)

    def operating(self, scopes: Scopes) -> OperatorClient:
        """Return an `OperatorClient` facade bound to `scopes` (each operation checks a runtime noun scope)."""
        return OperatorClient(self, scopes)

    def watching(self, role: str, scopes: Scopes) -> OperatorClient | RoleClient:
        """Return a log-watching facade (`OperatorClient` or `RoleClient`) for `role` and `scopes`.

        If `scopes` grants `runtime.log:read`, returns `OperatorClient` (full log
        visibility, even if `role` is also a protocol role). Otherwise returns
        `RoleClient` for `role` (visible entries determined by `RoleClient.can_see`).

        Raises:
            UnauthorizedRoleError: If `scopes` lacks `runtime.log:read` and `role` is not a
                protocol role.
        """
        if scopes.allows(READ, LOG):
            return OperatorClient(self, scopes)
        return self.acting(role)

    def watching_roles(self, roles: Iterable[str], scopes: Scopes) -> OperatorClient | RoleClient | MultiRoleWatcher:
        """Return a log-watching facade for a caller holding one or more `roles`.

        If `scopes` grants `runtime.log:read`, returns `OperatorClient`. Otherwise
        returns a watcher admitting entries visible to any protocol role in `roles`.
        """
        if scopes.allows(READ, LOG):
            return OperatorClient(self, scopes)
        role_list = tuple(roles)
        clients = tuple(self.acting(role) for role in role_list if role in self._roles)
        if len(clients) == 1:
            return clients[0]
        if len(clients) > 1:
            return MultiRoleWatcher(clients)
        if len(role_list) == 1:
            return self.acting(role_list[0])
        raise UnauthorizedRoleError(f"none of {list(role_list)} is a role of a protocol here, so nobody acts as it")

    # -- actor assignment --------------------------------------------------------------

    @contextmanager
    def assign(self, role: str, actor: Actor, *, fault: Fault | None = None, protocol: str | None = None) -> Iterator[None]:
        """Bind `actor` to `role` for the duration of the context manager.

        May be entered and exited while the runtime is running. By default
        (`protocol=None`), binds `actor` to all hosted versions of `role`
        (active and draining). Pass a specific protocol content hash in
        `protocol` to bind `actor` to one version only.

        Args:
            role: Protocol-qualified role name.
            actor: Callable invoked for each due turn.
            fault: Optional callback for unclassified actor exceptions. If
                provided, such errors do not terminate `run()`; instead, the
                runtime withdraws the actor, invokes `fault(error)`, and leaves
                the turn pending.
            protocol: Optional protocol content hash restricting this binding to
                a single version of `role`.

        Raises:
            UnknownRoleError: If `role` (or the requested `protocol` version) is
                not registered on the runtime.
            ValueError: If `actor` is not callable.
            DuplicateActorError: If any targeted `(protocol, role)` already has
                an assigned actor.
        """
        targets = self.role_versions(role)
        if protocol is not None:
            targets = [pair for pair in targets if pair[0].content_hash == protocol]
            if not targets:
                raise UnknownRoleError(f"there is no role '{role}' on protocol {protocol}")
        if not callable(actor):
            raise ValueError(f"the actor of '{role}' is not a function")
        keys = [(proto.content_hash, local) for proto, local in targets]
        for key in keys:
            if key in self._actors:
                raise DuplicateActorError(f"'{role}' has an actor already")
        for (proto, local), key in zip(targets, keys, strict=True):
            self._actors[key] = (role, proto, actor, fault)
            if self.dispatcher is not None:
                self.dispatcher.assign(proto, local, self._wrap_actor(role, actor), fault=fault)
        try:
            yield
        finally:
            for (proto, local), key in zip(targets, keys, strict=True):
                self._actors.pop(key, None)
                if self.dispatcher is not None:
                    self.dispatcher.unassign(proto, local)

    def assigned(self) -> list[str]:
        """Return the protocol-qualified names of roles with an assigned actor."""
        seen: dict[str, None] = {}
        for role_name, _, _, _ in self._actors.values():
            seen[role_name] = None
        return list(seen)

    # -- log consumers -----------------------------------------------------------------

    @contextmanager
    def attach(self, name: str, consumer: Consumer) -> Iterator[None]:
        """Register `consumer` under `name` for the duration of the context manager.

        Exposes the consumer to operators for position inspection, retry, and
        rewind.

        Raises:
            DuplicateConsumerError: If another consumer is already attached under `name`.
        """
        if name in self._consumers:
            raise DuplicateConsumerError(f"a consumer '{name}' is attached already")
        self._consumers[name] = consumer
        try:
            yield
        finally:
            self._consumers.pop(name, None)

    def consumers(self) -> dict[str, Consumer]:
        """Return attached consumers keyed by name in attachment order."""
        return dict(self._consumers)

    def consumer(self, name: str) -> Consumer:
        """Return the consumer attached under `name`, or raise `UnknownConsumerError`."""
        if name not in self._consumers:
            raise UnknownConsumerError(f"there is no consumer '{name}': the consumers are {', '.join(self._consumers) or 'none'}")
        return self._consumers[name]

    # -- agent telemetry ---------------------------------------------------------------

    async def emit_agent_event(self, turn: Turn, event: Mapping[str, Any]) -> None:
        """Emit `AgentEvent` for an agent's activity during `turn`; passed as an agent actor's `observe` callback."""
        await self._emit_telemetry(AgentEvent(turn, event), self.name(turn["protocol"], turn["role"]))

    async def _emit_telemetry(self, event: Told, role: str) -> None:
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
        protocol = self._all_protocols[turn["protocol"]]
        return TurnName(turn["protocol"], turn["role"], {key: held[key] for key in sorted(protocol.entry_keys()) if key in held})

    # -- dispatch loop -----------------------------------------------------------------

    async def run(self) -> None:
        """Run the dispatcher loop until `stop()`, executing each due turn in its own task.

        Raises:
            AlreadyRunningError: If the runtime is already running.
        """
        if self.dispatcher is not None:
            raise AlreadyRunningError("the runtime runs already")
        registrations: list[Registration] = [
            (proto, local, self._wrap_actor(role_name, actor))
            for (_, local), (role_name, proto, actor, _) in self._actors.items()
        ]
        faults = {
            (proto.content_hash, local): fault
            for (_, local), (_, proto, _, fault) in self._actors.items()
            if fault is not None
        }
        self.dispatcher = dispatcher = Dispatcher(self.host, self.log, registrations, policy=self.policy, escalate=self._handle_parked, faults=faults)
        self._task = asyncio.current_task()
        try:
            try:
                while not self._stopping:
                    # `pending()` exits after `idle` seconds with no new log entries or in-flight dispatches;
                    # looping resumes polling until shutdown is requested.
                    async with aclosing(dispatcher.pending(idle=self.idle)) as turns:
                        async for due in turns:
                            self._spawn_dispatch(dispatcher, due)
                            # Yield so the spawned task starts before pulling the next due turn.
                            await asyncio.sleep(0)
            except asyncio.CancelledError:
                if not self._cut:
                    raise
                # Internal cancellation from `stop()` or a fatal fault interrupted the wait loop.
                if self._task is not None:
                    self._task.uncancel()
            # Wait for dispatches whose actors have already begun so each either commits or aborts cleanly.
            while len(self._active) > 0:
                await asyncio.wait(list(self._active))
            if self._fault is not None:
                raise self._fault
        finally:
            # Ensure no dispatch task outlives `run()` on external cancellation or failure.
            for task in self._active:
                task.cancel()
            if len(self._active) > 0:
                await asyncio.wait(list(self._active))
            self.dispatcher = None
            self._task = None
            self._fault = None
            self._stopping = self._cut = False

    def stop(self) -> None:
        """Request graceful shutdown of `run()`.

        Stops accepting new turns and cancels dispatches still waiting in
        `Dispatching` listeners (leaving their turns pending). Waits for
        dispatches whose actors have already begun to finish so each either
        writes its message or leaves the log untouched.
        """
        if self._stopping:
            return
        self._stopping = True
        self._cancel_active(WAITING)

    def active_dispatches(self) -> list[ActiveDispatch]:
        """Return active dispatches in the order they started."""
        return [
            {"role": dispatch.role, "keys": dict(self.turn_name(dispatch.due["turn"]).keys), "attempt": dispatch.due["attempt"], "since": dispatch.since, "begun": dispatch.stage != WAITING}
            for dispatch in self._active.values()
        ]

    def _spawn_dispatch(self, dispatcher: Dispatcher, due: PendingDispatch) -> None:
        """Spawn an asyncio task to execute the dispatch for `due`."""
        turn = due["turn"]
        dispatch = _ActiveDispatch(due, self.name(turn["protocol"], turn["role"]), time.time())
        task = asyncio.create_task(self._run_dispatch(dispatcher, dispatch), name=f"dispatch {dispatch.role}")
        self._active[task] = dispatch

        def on_done(task: asyncio.Task[None]) -> None:
            del self._active[task]
            if not dispatch.entered:
                # Task was cancelled before `_run_dispatch` started; abort so the dispatcher leaves the turn pending.
                dispatcher.abort(due)

        task.add_done_callback(on_done)

    async def _run_dispatch(self, dispatcher: Dispatcher, dispatch: _ActiveDispatch) -> None:
        """Execute one dispatch: `Dispatching` waterfall and actor call, dispatcher outcome handling, and `DispatchFinished` notification.

        Any unhandled error triggers shutdown of `run()`.
        """
        dispatch.entered = True
        _ACTIVE_DISPATCH.set(dispatch)
        try:
            result = await dispatcher.execute(dispatch.due)
            dispatch.stage = ENDED
            if result is not None:
                self.on_dispatch(result)
                await self._emit_telemetry(DispatchFinished(result), dispatch.role)
        except Exception as error:
            # Unhandled actor fault, `TurnParked` listener exception, or `on_dispatch` error.
            dispatch.stage = ENDED
            if self._fault is None:
                self._fault = error
                self._stopping = True
                self._cancel_active(WAITING, WORKING)
            else:
                logger.error("dispatch for %s failed while shutting down on another error", dispatch.role, exc_info=error)

    def _cancel_active(self, *stages: str) -> None:
        """Interrupt the idle wait for the next turn and cancel active dispatches in `stages`.

        Cancelled dispatches wrote nothing, so their turns remain pending.
        """
        if self._task is not None and not self._cut:
            self._cut = True
            self._task.cancel()
        for task, dispatch in self._active.items():
            if dispatch.stage in stages:
                task.cancel()

    def _wrap_actor(self, role: str, actor: Actor) -> Actor:
        """Wrap `actor` for `role` in the `Dispatching` waterfall, marking the dispatch `WORKING` once `next` reaches `actor`.

        With no listeners, simply invokes `actor`.
        """

        def invoke(event: Dispatching) -> Any:
            # Inherited via ContextVar even if a waterfall listener runs `next()` inside a child task.
            dispatch = _ACTIVE_DISPATCH.get()
            if dispatch is not None:
                dispatch.stage = WORKING
            return actor(event.turn)

        async def wrapped(turn: Turn) -> Any:
            return await self.events.waterfall(Dispatching(role, turn), invoke)

        return wrapped

    async def _handle_parked(self, parked: Parked) -> None:
        """Invoke `on_parked(parked)` shielded from cancellation because the parked turn is already committed to the log.

        Any cancellation arriving during `on_parked` is re-raised after it completes.
        """
        telling = asyncio.ensure_future(self.on_parked(parked))
        try:
            await asyncio.shield(telling)
        except asyncio.CancelledError:
            if not telling.done():
                await asyncio.wait({telling})
            telling.result()  # Propagate any listener error so it terminates `run()`.
            raise

    def on_dispatch(self, result: DispatchResult) -> None:
        """Handle each completed actor dispatch; logs the outcome to the application logger by default."""
        role, keys = self.name(result["protocol"], result["role"]), json.dumps(result["keys"], ensure_ascii=False)
        if result["failed"] is not None:
            failed = result["failed"]
            if failed["kind"] == "fault":
                then = "actor unassigned; turn remains pending until reassigned"
            else:
                then = "parked" if failed["retry_after"] is None else f"retrying in {failed['retry_after']:g}s"
            logger.warning("%s %s failed on attempt %s (%s: %s): %s", role, keys, result["attempt"], failed["error"], failed["why"], then)
        elif result["submitted"] is not None:
            outcome = result["submitted"]["outcome"]
            if outcome["outcome"] == "accepted":
                logger.info("%s %s sent %s", role, keys, outcome.get("message"))
            else:
                logger.warning("%s %s returned a transaction rejected by the engine: %s", role, keys, json.dumps(outcome, ensure_ascii=False))

    async def on_parked(self, parked: Parked) -> None:
        """Handle each parked turn; logs an error and emits `TurnParked` in parallel by default.

        Exceptions raised by `TurnParked` listeners propagate and terminate `run()`.
        """
        logger.error("PARKED %s %s", self.name(parked["protocol"], parked["role"]), json.dumps(parked, ensure_ascii=False))
        await self.events.parallel(TurnParked(parked))

    # -- operator actions --------------------------------------------------------------

    def parked(self) -> list[Parked]:
        """Return currently parked turns recorded in the host log."""
        return self.host.parked()

    def release(self, role: str, keys: Mapping[str, Any], *, protocol: str | None = None) -> bool:
        """Release the parked turn for `role` in enactment `keys` for fresh re-dispatch.

        Writes the release to the log via the host, so a stopped runtime will
        dispatch the turn on next startup. Searches active and draining versions
        of `role` unless a specific `protocol` content hash is given.

        Returns:
            `True` if a matching parked turn was released, `False` otherwise.

        Raises:
            UnknownRoleError: If `role` is not registered on the runtime.
        """
        targets = self.role_versions(role)
        if protocol is not None:
            targets = [pair for pair in targets if pair[0].content_hash == protocol]
        for proto, name in targets:
            if self.dispatcher is not None:
                if self.dispatcher.release(proto.content_hash, name, keys):
                    return True
            elif self.host.release(proto.content_hash, name, keys) is not None:
                return True
        return False

