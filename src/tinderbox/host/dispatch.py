"""Log-driven reactive actor dispatch.

Dispatch is driven strictly by log entries::

    log entry -> role record changes -> role has enabled message -> actor invoked -> submitted transaction becomes a log entry

Nothing polls for protocol state; dispatch propagates as entries arrive and
terminates naturally when a record change leaves no message enabled or an actor
returns ``None``.

An **actor** implements one role of one protocol: a callable mapping a ``Turn``
(the role's currently enabled templates and record for one enactment) to a
transaction, or ``None`` for no move. Coroutine functions are preferred; plain
functions are also accepted.

Dispatch controls *when* a role is invoked, never whether it chooses to send: a
role that remains enabled after its own message is invoked again for as long as
the protocol permits. Dispatch does not initiate enactments; callers start an
enactment by passing the opening transaction to ``Host.submit``.

Failed turns remain pending: transient failures are retried under ``RetryPolicy``,
while permanent or exhausted failures are parked in the log and escalated to
the operator (``retries.py``), preventing a restarted dispatcher from
re-invoking parked turns.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections import deque
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, Literal, Protocol as Port, TypedDict

from charter.model.identity import canonical_json
from charter.model.protocol import Protocol

from tinderbox.host.entries import FORM, Parked
from tinderbox.host.host import Host, LogEntry, SubmitResult, Turn
from tinderbox.host.retries import RetryPolicy

Actor = Callable[[Turn], Awaitable[Any] | Any]
"""Callable mapping a ``Turn`` to a transaction or ``None`` (sync or async).

Coroutine results are awaited; plain functions execute inline on the event loop
and must not block. Returned transactions are validated by the engine.
"""

Registration = tuple[Protocol, str, Actor]
"""Actor registration tuple ``(protocol, role, actor)`` passed to ``Dispatcher``."""

Fault = Callable[[Exception], None]
"""Callback invoked with an unclassified actor exception (a program fault).

The dispatcher unassigns the actor before invoking this callback.
"""


class FollowableLog(Port):
    """Minimal read/wait log protocol required by ``Dispatcher``."""

    def read(self, start: int, limit: int) -> Sequence[LogEntry]: ...

    def end(self) -> int: ...

    def wait(self, offset: int, timeout: float) -> bool: ...


class DispatchFailure(TypedDict):
    """Failure details recorded on a ``DispatchResult``.

    Attributes:
        error: Exception class name.
        why: Exception message string.
        kind: ``"transient"``, ``"permanent"``, or ``"fault"`` (unclassified
            exception; the actor is unassigned and the turn remains pending until
            a new actor is assigned).
        retry_after: Seconds until the next retry attempt, or ``None`` if
            parked or ``kind == "fault"``.
    """

    error: str
    why: str
    kind: Literal["transient", "permanent", "fault"]
    retry_after: float | None


class DispatchResult(TypedDict):
    """Outcome of a single actor invocation.

    Attributes:
        cause: Offset of the triggering log entry, or ``None`` for turns
            already enabled at startup or released by an operator.
        protocol: Protocol content hash.
        role: Role name.
        keys: Entry-key values identifying the enactment.
        attempt: 1-based attempt count for this record state.
        submitted: ``Host.submit`` result, or ``None`` if the actor returned
            ``None`` or failed.
        failed: ``DispatchFailure`` details if the actor raised an exception, else ``None``.
    """

    cause: int | None
    protocol: str
    role: str
    keys: dict[str, Any]
    attempt: int
    submitted: SubmitResult | None
    failed: DispatchFailure | None


class PendingDispatch(TypedDict):
    """A turn ready for actor invocation, holding an exclusive single-flight lock on its ``TurnKey``.

    Once yielded by ``pending()``, the ``(protocol, role, enactment)`` key stays
    in flight until ``complete()``, ``fail()``, or ``abort()`` is called.

    Attributes:
        turn: ``Turn`` payload to pass to the actor.
        cause: Offset of the triggering log entry, or ``None`` (as in ``DispatchResult``).
        attempt: 1-based attempt number for this turn.
    """

    turn: Turn
    cause: int | None
    attempt: int


Escalate = Callable[[Parked], Awaitable[None] | None]
"""Deployment callback notified when a turn is parked (sync or async).

Called upon parking and again on startup if a new dispatcher encounters an
unreleased parked turn in the log.
"""

TurnKey = tuple[str, str, bytes]
"""Unique key for one role in one enactment: ``(protocol_hash, role, canonical_entry_keys_json)``."""


@dataclass
class _Retry:
    """Scheduled retry for a failed turn; ``due`` is the monotonic-clock timestamp for the next attempt."""

    due: float
    protocol: str
    role: str
    keys: dict[str, Any]
    attempt: int
    cause: int | None


class Dispatcher:
    """Drives actors for a single ``Host`` reactively from its log.

    Determines which turns are due and records invocation outcomes without
    spawning ``asyncio`` tasks. Callers pull turns from ``pending()`` and execute
    them with any concurrency strategy (for example, a runtime spawning one
    task per invocation; see ``docs/host.md``, "Single-flight dispatch"), or iterate ``run()``
    for sequential single-turn dispatch.

    On construction, captures the current log end and queues every currently
    enabled non-parked turn for each registered role. Once those initial turns
    are drained, tails the log from that cursor and dispatches each role whose
    record changes and still has an enabled message. All durable state lives in
    the log, so a fresh dispatcher resumes cleanly on restart.

    Roles without an assigned actor are skipped; external submissions for them
    (such as human form inputs) appear as ordinary log entries. ``assign()``
    and ``unassign()`` attach or detach actors dynamically while the dispatcher
    is running; a newly assigned actor immediately receives all currently pending
    non-parked turns, making registration order irrelevant.

    Exceptions not classified by *policy* are treated as actor program faults
    and propagate out of ``run()`` unless a ``Fault`` callback is registered
    for that role, in which case the actor is unassigned and the callback is
    invoked. Parked turns and releases are recorded in the log; inspect them
    with ``parked()`` and re-enable one with ``release()``. A restarted
    dispatcher skips parked turns and re-escalates them via *escalate*.

    Args:
        host: Host owning the protocol records.
        log: Log followed for new entries.
        actors: Initial ``(protocol, role, actor)`` registrations.
        policy: Retry and parking policy for actor exceptions; defaults to
            ``RetryPolicy()``.
        escalate: Optional callback notified whenever a turn is parked (and on
            startup for existing unreleased parked turns).
        faults: Optional mapping of ``(protocol_name, role)`` to a ``Fault``
            callback for actors in *actors*, equivalent to the *fault* argument
            of ``assign()``.
    """

    def __init__(
        self,
        host: Host,
        log: FollowableLog,
        actors: Sequence[Registration],
        *,
        policy: RetryPolicy | None = None,
        escalate: Escalate | None = None,
        faults: Mapping[tuple[str, str], Fault] | None = None,
    ) -> None:
        self._host = host
        self._log = log
        self._policy = policy if policy is not None else RetryPolicy()
        self._escalate = escalate
        self._actors: dict[tuple[str, str], Actor] = {}
        self._faults: dict[tuple[str, str], Fault] = {}
        self._entry_keys: dict[str, list[str]] = {}
        # Log end offset when each TurnKey was last dispatched (prevents redundant re-dispatch).
        self._dispatched_at: dict[TurnKey, int] = {}
        self._retries: dict[TurnKey, _Retry] = {}
        self._cursor = log.end()
        # Roles whose existing parked turns still need to be escalated after actor registration.
        self._pending_escalations: list[tuple[str, str]] = []
        # Turns queued without a triggering log entry (initial startup, released, or dirty follow-ups).
        self._pending: deque[tuple[str, str, dict[str, Any], int | None]] = deque()
        # Turn keys with an active dispatch (single-flight per (protocol, role, enactment)).
        self._in_flight: set[TurnKey] = set()
        # In-flight turn keys whose record changed while active; coalesced into one follow-up dispatch on completion.
        self._dirty: dict[TurnKey, tuple[dict[str, Any], int | None]] = {}
        # Signaled when actor assignments or in-flight state change to interrupt log waiting.
        self._wakeup = asyncio.Event()
        # Snapshot currently parked turn keys once for initial actor registrations.
        parked_keys = self._parked_keys()
        for protocol, role, actor in actors:
            self._register_actor(protocol, role, actor, None, parked_keys)
            if faults is not None:
                if (protocol.content_hash, role) in faults:
                    self._faults[(protocol.content_hash, role)] = faults[(protocol.content_hash, role)]
                elif (protocol.name, role) in faults:
                    self._faults[(protocol.content_hash, role)] = faults[(protocol.name, role)]

    # -- Actor registration ------------------------------------------------------------

    def assign(self, protocol: Protocol, role: str, actor: Actor, *, fault: Fault | None = None) -> None:
        """Assign *actor* to *role* of *protocol* (safe while the dispatcher is running).

        Immediately queues every non-parked turn currently pending for *role* (once
        per enactment), re-escalates any parked turns for *role*, and dispatches
        subsequent turns from the log.

        Args:
            protocol: Protocol definition.
            role: Role name within *protocol*.
            actor: Callable implementing the role.
            fault: Optional callback for unclassified exceptions. If provided,
                an unclassified error unassigns the actor and invokes *fault*
                (leaving the turn pending) instead of propagating out of ``run()``.

        Raises:
            ValueError: If *protocol* is not a ``Protocol``, *actor* is not
                callable, or *role* already has an actor assigned.
        """
        self._register_actor(protocol, role, actor, fault, self._parked_keys())

    def _parked_keys(self) -> set[TurnKey]:
        return {(parked["protocol"], parked["role"], canonical_json(parked["keys"])) for parked in self._host.parked()}

    def _register_actor(self, protocol: Protocol, role: str, actor: Actor, fault: Fault | None, parked_keys: set[TurnKey]) -> None:
        if not isinstance(protocol, Protocol):
            raise ValueError(f"an actor is given for a protocol, not for {protocol!r}")
        if not callable(actor):
            raise ValueError(f"the actor of '{role}' of protocol '{protocol.name}' is not a function")
        key = (protocol.content_hash, role)
        if key in self._actors:
            raise ValueError(f"'{role}' of protocol '{protocol.name}' has two actors")
        self._actors[key] = actor
        if fault is not None:
            self._faults[key] = fault
        self._entry_keys[protocol.content_hash] = sorted(protocol.entry_keys())
        for turn in self._host.turns(*key):
            if (*key, canonical_json(self._entry_key_values(turn))) not in parked_keys:
                self._pending.append((*key, self._entry_key_values(turn), None))
        self._pending_escalations.append(key)
        self._wakeup.set()

    def unassign(self, protocol: Protocol, role: str) -> None:
        """Detach the actor from *role* of *protocol* (no-op if none is assigned).

        Stops future dispatches for *role*. Queued turns (including pending
        retries) remain pending until a new actor is assigned; any in-flight
        invocation runs to completion.
        """
        self._unregister_actor((protocol.content_hash, role))

    def _unregister_actor(self, key: tuple[str, str]) -> None:
        self._actors.pop(key, None)
        self._faults.pop(key, None)
        self._pending = deque(item for item in self._pending if (item[0], item[1]) != key)
        for waiting in [waiting for waiting in self._retries if (waiting[0], waiting[1]) == key]:
            del self._retries[waiting]
        self._pending_escalations = [pending for pending in self._pending_escalations if pending != key]

    # -- Operator controls -------------------------------------------------------------

    def parked(self) -> list[Parked]:
        """Return all currently parked turns from the log."""
        return self._host.parked()

    def release(self, protocol: str, role: str, keys: Mapping[str, Any]) -> bool:
        """Release a parked turn so it is dispatched again as attempt 1.

        Appends a release entry via the host. Returns ``False`` if no matching
        turn is currently parked.
        """
        if self._host.release(protocol, role, keys) is None:
            return False
        self._pending.append((protocol, role, dict(keys), None))
        return True

    # -- Dispatch scheduling -----------------------------------------------------------

    async def pending(self, *, idle: float | None = 0.0) -> AsyncGenerator[PendingDispatch]:
        """Yield pending turns in order, keeping each ``TurnKey`` in flight until reported.

        The caller invokes the actor and reports completion via ``complete()``,
        ``fail()``, or ``abort()``—or delegates both to ``execute()``.
        Stopping iteration and calling ``pending()`` again resumes from the same
        position.

        Args:
            idle: Controls when the generator exits once caught up. If ``0``,
                exits immediately at log end; if positive, exits after *idle*
                seconds with no new entries; if ``None``, runs indefinitely.
                Never exits while retries are pending or any ``TurnKey`` is
                in flight.
        """
        while True:
            if len(self._pending_escalations) > 0:
                # Re-escalate any unreleased parked turns for newly registered roles.
                pending_roles, self._pending_escalations = self._pending_escalations, []
                for parked in self._host.parked():
                    if (parked["protocol"], parked["role"]) in pending_roles:
                        await self._notify_parked(parked)
                continue
            if len(self._pending) > 0:
                found, role, keys, cause = self._pending.popleft()
                # Skip released turns whose role currently has no actor; they will dispatch on assignment.
                turn = self._host.turn(found, role, keys) if (found, role) in self._actors else None
                if turn is not None and (cause is None or self._dispatched_at.get((found, role, canonical_json(keys)), -1) <= cause):
                    pending = self._claim_turn(cause, turn, 1)
                    if pending is not None:
                        yield pending
                continue
            retry = self._pop_due_retry()
            if retry is not None:
                turn = self._host.turn(retry.protocol, retry.role, retry.keys)
                if turn is not None:
                    pending = self._claim_turn(retry.cause, turn, retry.attempt)
                    if pending is not None:
                        yield pending
                continue
            entries = self._log.read(self._cursor, 100)
            for kept in entries:
                self._cursor = kept.offset + 1
                pending = self._dispatch_for_entry(kept)
                if pending is not None:
                    yield pending
            if len(entries) > 0:
                continue
            # Log wait blocks, so run it in a worker thread to keep the event loop responsive.
            if len(self._retries) > 0:
                # Wake either on a new log entry or when the next retry backoff elapses.
                soonest = min(retry.due for retry in self._retries.values()) - time.monotonic()
                await self._wait(max(0.0, min(soonest, 1.0)))
            elif len(self._in_flight) > 0:
                # An in-flight dispatch may append an entry or release a dirty TurnKey when it finishes.
                await self._wait(1.0)
            elif idle is None:
                await self._wait(1.0)
            elif idle <= 0 or not await self._wait(idle):
                return

    async def run(self, *, idle: float | None = 0.0) -> AsyncGenerator[DispatchResult]:
        """Sequentially invoke actors for each due turn via ``execute()`` and yield ``DispatchResult`` dicts.

        Built-in driver for hosts running without a separate runtime. *idle*
        behaves as in ``pending()``.
        """
        async with aclosing(self.pending(idle=idle)) as turns:
            async for pending in turns:
                result = await self.execute(pending)
                if result is not None:
                    yield result

    async def _wait(self, seconds: float) -> bool:
        """Wait up to *seconds* for a new log entry past ``_cursor`` or an actor-assignment wakeup.

        Returns ``True`` if new work may be ready, or ``False`` on timeout.
        """
        self._wakeup.clear()
        if len(self._pending) > 0 or len(self._pending_escalations) > 0:
            return True
        entry = asyncio.ensure_future(asyncio.to_thread(self._log.wait, self._cursor, seconds))
        woken = asyncio.ensure_future(self._wakeup.wait())
        try:
            await asyncio.wait({entry, woken}, return_when=asyncio.FIRST_COMPLETED)
            return entry.result() if entry.done() else True
        finally:
            # The log-wait thread exits on its own timeout; its result is discarded on cancellation.
            woken.cancel()
            entry.cancel()

    def _pop_due_retry(self) -> _Retry | None:
        """Pop and return the oldest failed turn whose retry backoff has elapsed, or ``None``."""
        now = time.monotonic()
        due = [(retry.due, key) for key, retry in self._retries.items() if retry.due <= now]
        return self._retries.pop(min(due)[1]) if len(due) > 0 else None

    def _dispatch_for_entry(self, entry: LogEntry) -> PendingDispatch | None:
        """Return a ``PendingDispatch`` triggered by log entry *entry*, or ``None`` if not dispatchable.

        Returns ``None`` for non-message entries, unassigned roles, roles with
        no enabled message, or turn keys already dispatched after ``entry.offset``.
        """
        payload = entry.value
        if payload["form"] != FORM:
            return None  # Ignore turn lifecycle entries (parked/released).
        found, role = payload["message"]["protocol"], payload["role"]
        if (found, role) not in self._actors:
            return None
        turn = self._host.turn(found, role, payload["message"]["keys"])
        if turn is None:
            return None
        if self._dispatched_at.get((found, role, canonical_json(self._entry_key_values(turn))), -1) > entry.offset:
            # This enactment was already dispatched with a record including this entry.
            return None
        return self._claim_turn(entry.offset, turn, 1)

    def _claim_turn(self, cause: int | None, turn: Turn, attempt: int) -> PendingDispatch | None:
        """Mark the ``TurnKey`` for *turn* in flight and return a ``PendingDispatch``, or mark it dirty if already in flight.

        If the key already has an in-flight invocation, returns ``None`` and
        records it in ``_dirty`` so ``pending()`` yields the key once more after
        the active invocation finishes, using the updated record.
        """
        found, role, keys = turn["protocol"], turn["role"], self._entry_key_values(turn)
        key = (found, role, canonical_json(keys))
        if key in self._in_flight:
            self._dirty[key] = (keys, cause)
            return None
        if attempt == 1:
            # Record changed or operator released the turn: discard any stale retry for the previous state.
            self._retries.pop(key, None)
        self._dispatched_at[key] = self._log.end()
        self._in_flight.add(key)
        return {"turn": turn, "cause": cause, "attempt": attempt}

    # -- Dispatch execution and outcomes -----------------------------------------------

    async def execute(self, pending: PendingDispatch) -> DispatchResult | None:
        """Invoke the actor for *pending* and record the outcome via ``complete()``, ``fail()``, or ``abort()``.

        Returns ``None`` if the role was unassigned before execution (leaving
        the turn pending for future reassignment). On ``asyncio.CancelledError``,
        calls ``abort(pending)`` and re-raises.
        """
        turn = pending["turn"]
        actor = self._actors.get((turn["protocol"], turn["role"]))
        if actor is None:
            self._dispatched_at.pop(self._turn_key(pending), None)
            self._release_key(pending)
            return None
        try:
            transaction = actor(turn)
            if inspect.isawaitable(transaction):
                transaction = await transaction
        except asyncio.CancelledError:
            self.abort(pending)
            raise
        except Exception as error:
            return await self.fail(pending, error)
        return self.complete(pending, transaction)

    def complete(self, pending: PendingDispatch, transaction: Any) -> DispatchResult:
        """Record an actor's return value (*transaction* or ``None``) and release the ``TurnKey``.

        Submits non-``None`` transactions to the host with ``cause`` (if set)
        and ``attempt`` (if > 1) in the envelope.
        """
        result = self._make_result(pending)
        try:
            if transaction is not None:
                envelope: dict[str, Any] = {} if pending["cause"] is None else {"cause": pending["cause"]}
                if pending["attempt"] > 1:
                    envelope["attempt"] = pending["attempt"]
                result["submitted"] = self._host.submit(result["role"], transaction, envelope=envelope)
        finally:
            self._release_key(pending)
        return result

    async def fail(self, pending: PendingDispatch, error: Exception) -> DispatchResult:
        """Handle an exception raised by an actor and release the ``TurnKey``.

        Applies ``RetryPolicy`` to schedule a retry or park and escalate the
        turn. Unclassified exceptions are treated as program faults: if a
        ``Fault`` callback is registered for the role, unassigns the actor and
        invokes it; otherwise re-raises *error*.
        """
        result = self._make_result(pending)
        found, role = result["protocol"], result["role"]
        try:
            if isinstance(error, self._policy.failures):
                result["failed"] = await self._handle_failure(result, error)
                return result
            fault = self._faults.get((found, role))
            if fault is None:
                raise error
            # Unclassified actor fault handled by the registered fault callback; turn remains pending.
            self._unregister_actor((found, role))
            result["failed"] = {"error": type(error).__name__, "why": str(error), "kind": "fault", "retry_after": None}
            fault(error)
            return result
        finally:
            self._release_key(pending)

    def abort(self, pending: PendingDispatch) -> None:
        """Abort an in-flight turn without writing to the log, release its ``TurnKey``, and re-queue it at the same attempt count."""
        key = self._turn_key(pending)
        found, role, _ = key
        keys = self._entry_key_values(pending["turn"])
        self._dispatched_at.pop(key, None)
        dirty = self._dirty.pop(key, None)
        self._in_flight.discard(key)
        if (found, role) in self._actors:
            if pending["attempt"] > 1:
                self._retries[key] = _Retry(time.monotonic(), found, role, keys, pending["attempt"], pending["cause"])
            else:
                self._pending.appendleft((found, role, keys, pending["cause"] if dirty is None else dirty[1]))
        self._wakeup.set()

    def _turn_key(self, pending: PendingDispatch) -> TurnKey:
        turn = pending["turn"]
        return (turn["protocol"], turn["role"], canonical_json(self._entry_key_values(turn)))

    def _make_result(self, pending: PendingDispatch) -> DispatchResult:
        turn = pending["turn"]
        return {"cause": pending["cause"], "protocol": turn["protocol"], "role": turn["role"], "keys": self._entry_key_values(turn), "attempt": pending["attempt"], "submitted": None, "failed": None}

    def _release_key(self, pending: PendingDispatch) -> None:
        """Clear *pending*'s ``TurnKey`` from ``_in_flight`` and promote any dirty entry to ``_pending``."""
        key = self._turn_key(pending)
        self._in_flight.discard(key)
        dirty = self._dirty.pop(key, None)
        if dirty is not None:
            keys, cause = dirty
            self._pending.append((key[0], key[1], keys, cause))
        # Wake ``pending()``: releasing an in-flight key may expose a dirty re-dispatch or allow idle exit.
        self._wakeup.set()

    async def _handle_failure(self, result: DispatchResult, error: Exception) -> DispatchFailure:
        """Schedule a retry or park and escalate the failed turn in *result* under ``_policy``."""
        policy, attempt = self._policy, result["attempt"]
        kind = policy.kind(error)
        failure: DispatchFailure = {"error": type(error).__name__, "why": str(error), "kind": kind, "retry_after": None}
        key = (result["protocol"], result["role"], canonical_json(result["keys"]))
        if kind == "transient" and attempt < policy.attempts:
            failure["retry_after"] = policy.wait(attempt)
            self._retries[key] = _Retry(time.monotonic() + failure["retry_after"], result["protocol"], result["role"], result["keys"], attempt + 1, result["cause"])
            return failure
        parked: Parked = {
            "protocol": result["protocol"],
            "role": result["role"],
            "keys": result["keys"],
            "cause": result["cause"],
            "error": failure["error"],
            "why": failure["why"],
            "reason": "permanent" if kind == "permanent" else "exhausted",
            "attempts": attempt,
        }
        self._host.park(parked)
        # The log records the turn as parked after any updates that arrived while in flight; clear dirty state.
        self._dirty.pop(key, None)
        await self._notify_parked(parked)
        return failure

    async def _notify_parked(self, parked: Parked) -> None:
        if self._escalate is not None:
            told = self._escalate(parked)
            if inspect.isawaitable(told):
                await told

    def _entry_key_values(self, turn: Turn) -> dict[str, Any]:
        """Extract the enactment's entry-key values from *turn*'s record (external keys from ``seed``, others from ``entry``)."""
        record = turn["record"]
        held = {**record["seed"], **record["entry"]}
        return {key: held[key] for key in self._entry_keys[turn["protocol"]]}
