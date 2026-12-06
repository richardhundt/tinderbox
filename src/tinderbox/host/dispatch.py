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

Failed turns remain owed: transient failures are retried under ``RetryPolicy``,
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

from flint.model.identity import canonical_json
from flint.model.protocol import Protocol

from tinderbox.host.entries import FORM, Parked
from tinderbox.host.host import Host, Kept, Submitted, Turn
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


class Followed(Port):
    """Minimal read/wait log protocol required by ``Dispatcher``."""

    def read(self, start: int, limit: int) -> Sequence[Kept]: ...

    def end(self) -> int: ...

    def wait(self, offset: int, timeout: float) -> bool: ...


class Failed(TypedDict):
    """Failure details recorded on an ``Asked`` result.

    Attributes:
        error: Exception class name.
        why: Exception message string.
        kind: ``"transient"``, ``"permanent"``, or ``"fault"`` (unclassified
            exception; the actor is unassigned and the turn remains owed until
            a new actor is assigned).
        again: Seconds until the next retry attempt, or ``None`` if parked or
            ``kind == "fault"``.
    """

    error: str
    why: str
    kind: Literal["transient", "permanent", "fault"]
    again: float | None


class Asked(TypedDict):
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
        failed: ``Failed`` details if the actor raised an exception, else ``None``.
    """

    cause: int | None
    protocol: str
    role: str
    keys: dict[str, Any]
    attempt: int
    submitted: Submitted | None
    failed: Failed | None


class Due(TypedDict):
    """A turn ready for actor invocation, holding an exclusive lock on its lane.

    A **lane** is one ``(protocol, role, enactment)`` triple. Once yielded by
    ``due()``, the turn holds its lane until ``ended()``, ``failed()``, or
    ``dropped()`` is called.

    Attributes:
        turn: ``Turn`` payload to pass to the actor.
        cause: Offset of the triggering log entry, or ``None`` (as in ``Asked``).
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

_Key = tuple[str, str, bytes]
"""Lane identifier: ``(protocol_hash, role, canonical_entry_keys_json)``."""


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
    spawning ``asyncio`` tasks. Callers pull turns from ``due()`` and execute
    them with any concurrency strategy (for example, a runtime spawning one
    task per invocation; see ``docs/host.md``, "Lanes"), or iterate ``run()``
    for sequential single-turn dispatch.

    On construction, captures the current log end and queues every currently
    enabled non-parked turn for each registered role. Once those initial turns
    are drained, tails the log from that cursor and dispatches each role whose
    record changes and still has an enabled message. All durable state lives in
    the log, so a fresh dispatcher resumes cleanly on restart.

    Roles without an assigned actor are skipped; external submissions for them
    (such as human form inputs) appear as ordinary log entries. ``assign()``
    and ``unassign()`` attach or detach actors dynamically while the dispatcher
    is running; a newly assigned actor immediately receives all currently owed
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
        log: Followed,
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
        # For each enactment of a role, the end of the log when its actor was last asked.
        self._asked_at: dict[_Key, int] = {}
        self._retries: dict[_Key, _Retry] = {}
        self._cursor = log.end()
        # The roles whose parked turns the operator has not been told of since their actor came.
        self._untold: list[tuple[str, str]] = []
        # The turns that are owed without an entry of the log to say so, each with its cause, if it has one.
        self._first: deque[tuple[str, str, dict[str, Any], int | None]] = deque()
        # The lanes that have an ask open: a lane is a role in an enactment.
        self._taken: set[_Key] = set()
        # For a lane whose record changed while its ask was open: the enactment and the entry, for the ask after it.
        self._again: dict[_Key, tuple[dict[str, Any], int | None]] = {}
        # Set when an actor is given, so that a wait for the next entry ends.
        self._woken = asyncio.Event()
        # The parked turns are read once for the actors that the dispatcher begins with.
        parked_now = self._parked_now()
        for protocol, role, actor in actors:
            self._give(protocol, role, actor, None, parked_now)
            if faults is not None and (protocol.name, role) in faults:
                self._faults[(protocol.content_hash, role)] = faults[(protocol.name, role)]

    # -- who acts as a role --------------------------------------------------------------

    def assign(self, protocol: Protocol, role: str, actor: Actor, *, fault: Fault | None = None) -> None:
        """Assign *actor* to *role* of *protocol* (safe while the dispatcher is running).

        Immediately queues every non-parked turn currently owed to *role* (once
        per enactment), re-escalates any parked turns for *role*, and dispatches
        subsequent turns from the log.

        Args:
            protocol: Protocol definition.
            role: Role name within *protocol*.
            actor: Callable implementing the role.
            fault: Optional callback for unclassified exceptions. If provided,
                an unclassified error unassigns the actor and invokes *fault*
                (leaving the turn owed) instead of propagating out of ``run()``.

        Raises:
            ValueError: If *protocol* is not a ``Protocol``, *actor* is not
                callable, or *role* already has an actor assigned.
        """
        self._give(protocol, role, actor, fault, self._parked_now())

    def _parked_now(self) -> set[_Key]:
        return {(parked["protocol"], parked["role"], canonical_json(parked["keys"])) for parked in self._host.parked()}

    def _give(self, protocol: Protocol, role: str, actor: Actor, fault: Fault | None, parked_now: set[_Key]) -> None:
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
            if (*key, canonical_json(self._keys(turn))) not in parked_now:
                self._first.append((*key, self._keys(turn), None))
        self._untold.append(key)
        self._woken.set()

    def unassign(self, protocol: Protocol, role: str) -> None:
        """Detach the actor from *role* of *protocol* (no-op if none is assigned).

        Stops future dispatches for *role*. Queued turns (including pending
        retries) remain owed until a new actor is assigned; any in-flight
        invocation runs to completion.
        """
        self._withdraw((protocol.content_hash, role))

    def _withdraw(self, key: tuple[str, str]) -> None:
        self._actors.pop(key, None)
        self._faults.pop(key, None)
        self._first = deque(owed for owed in self._first if (owed[0], owed[1]) != key)
        for waiting in [waiting for waiting in self._retries if (waiting[0], waiting[1]) == key]:
            del self._retries[waiting]
        self._untold = [untold for untold in self._untold if untold != key]

    # -- the operator ------------------------------------------------------------------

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
        self._first.append((protocol, role, dict(keys), None))
        return True

    # -- which turn is due ---------------------------------------------------------------

    async def due(self, *, idle: float | None = 0.0) -> AsyncGenerator[Due]:
        """Yield due turns in order, holding each turn's lane until reported.

        The caller invokes the actor and reports completion via ``ended()``,
        ``failed()``, or ``dropped()``—or delegates both to ``answered()``.
        Stopping iteration and calling ``due()`` again resumes from the same
        position.

        Args:
            idle: Controls when the generator exits once caught up. If ``0``,
                exits immediately at log end; if positive, exits after *idle*
                seconds with no new entries; if ``None``, runs indefinitely.
                Never exits while retries are pending or any lane has an
                in-flight invocation.
        """
        while True:
            if len(self._untold) > 0:
                # The operator is told again of what the log has parked, and nobody has released, for each role that got an actor.
                untold, self._untold = self._untold, []
                for parked in self._host.parked():
                    if (parked["protocol"], parked["role"]) in untold:
                        await self._tell(parked)
                continue
            if len(self._first) > 0:
                found, role, keys, cause = self._first.popleft()
                # A released turn of a role that has no actor now is owed: it is asked when an actor comes.
                turn = self._host.turn(found, role, keys) if (found, role) in self._actors else None
                if turn is not None and (cause is None or self._asked_at.get((found, role, canonical_json(keys)), -1) <= cause):
                    given = self._given(cause, turn, 1)
                    if given is not None:
                        yield given
                continue
            retry = self._due()
            if retry is not None:
                turn = self._host.turn(retry.protocol, retry.role, retry.keys)
                if turn is not None:
                    given = self._given(retry.cause, turn, retry.attempt)
                    if given is not None:
                        yield given
                continue
            entries = self._log.read(self._cursor, 100)
            for kept in entries:
                self._cursor = kept.offset + 1
                given = self._after(kept)
                if given is not None:
                    yield given
            if len(entries) > 0:
                continue
            # Nothing to read.  The log's wait blocks, so it has a thread; the loop is free meanwhile.
            if len(self._retries) > 0:
                # An entry wakes the wait; else the time of a turn that failed comes.
                soonest = min(retry.due for retry in self._retries.values()) - time.monotonic()
                await self._wait(max(0.0, min(soonest, 1.0)))
            elif len(self._taken) > 0:
                # An ask is open: what it gives is an entry, and the lane that it frees may be owed a turn.
                await self._wait(1.0)
            elif idle is None:
                await self._wait(1.0)
            elif idle <= 0 or not await self._wait(idle):
                return

    async def run(self, *, idle: float | None = 0.0) -> AsyncGenerator[Asked]:
        """Sequentially invoke actors for each due turn via ``answered()`` and yield ``Asked`` results.

        Built-in driver for hosts running without a separate runtime. *idle*
        behaves as in ``due()``.
        """
        async with aclosing(self.due(idle=idle)) as turns:
            async for due in turns:
                asked = await self.answered(due)
                if asked is not None:
                    yield asked

    async def _wait(self, seconds: float) -> bool:
        """Wait up to *seconds* for a new log entry past ``_cursor`` or an actor-assignment wakeup.

        Returns ``True`` if new work may be ready, or ``False`` on timeout.
        """
        self._woken.clear()
        if len(self._first) > 0 or len(self._untold) > 0:
            return True
        entry = asyncio.ensure_future(asyncio.to_thread(self._log.wait, self._cursor, seconds))
        woken = asyncio.ensure_future(self._woken.wait())
        try:
            await asyncio.wait({entry, woken}, return_when=asyncio.FIRST_COMPLETED)
            return entry.result() if entry.done() else True
        finally:
            # The thread of the log's wait ends by its own time limit; nothing reads what it gives.
            woken.cancel()
            entry.cancel()

    def _due(self) -> _Retry | None:
        """Pop and return the oldest failed turn whose retry backoff has elapsed, or ``None``."""
        now = time.monotonic()
        due = [(retry.due, key) for key, retry in self._retries.items() if retry.due <= now]
        return self._retries.pop(min(due)[1]) if len(due) > 0 else None

    def _after(self, kept: Kept) -> Due | None:
        """Return a ``Due`` turn triggered by log entry *kept*, or ``None`` if not dispatchable.

        Returns ``None`` for non-message entries, unassigned roles, roles with
        no enabled message, or lanes already dispatched after ``kept.offset``.
        """
        entry = kept.value
        if entry["form"] != FORM:
            return None  # an entry of a turn, parked or released, is not a message
        found, role = entry["message"]["protocol"], entry["role"]
        if (found, role) not in self._actors:
            return None
        turn = self._host.turn(found, role, entry["message"]["keys"])
        if turn is None:
            return None
        if self._asked_at.get((found, role, canonical_json(self._keys(turn))), -1) > kept.offset:
            # The actor was asked with a record that had this entry already.
            return None
        return self._given(kept.offset, turn, 1)

    def _given(self, cause: int | None, turn: Turn, attempt: int) -> Due | None:
        """Claim the lane for *turn* and return a ``Due``, or queue a follow-up if the lane is busy.

        If the lane already has an in-flight invocation, returns ``None`` and
        records a pending follow-up so ``due()`` yields the lane once more
        after the active invocation finishes, using the updated record.
        """
        found, role, keys = turn["protocol"], turn["role"], self._keys(turn)
        key = (found, role, canonical_json(keys))
        if key in self._taken:
            self._again[key] = (keys, cause)
            return None
        if attempt == 1:
            # The record changed, or the operator released the turn: what failed before is of another turn.
            self._retries.pop(key, None)
        self._asked_at[key] = self._log.end()
        self._taken.add(key)
        return {"turn": turn, "cause": cause, "attempt": attempt}

    # -- what came of an ask -----------------------------------------------------------

    async def answered(self, due: Due) -> Asked | None:
        """Invoke the actor for *due* and record the outcome via ``ended()``, ``failed()``, or ``dropped()``.

        Returns ``None`` if the role was unassigned before execution (leaving
        the turn owed for future reassignment). On ``asyncio.CancelledError``,
        calls ``dropped(due)`` and re-raises.
        """
        turn = due["turn"]
        actor = self._actors.get((turn["protocol"], turn["role"]))
        if actor is None:
            self._asked_at.pop(self._lane(due), None)
            self._free(due)
            return None
        try:
            transaction = actor(turn)
            if inspect.isawaitable(transaction):
                transaction = await transaction
        except asyncio.CancelledError:
            self.dropped(due)
            raise
        except Exception as error:
            return await self.failed(due, error)
        return self.ended(due, transaction)

    def ended(self, due: Due, transaction: Any) -> Asked:
        """Record an actor's return value (*transaction* or ``None``) and release the lane.

        Submits non-``None`` transactions to the host with ``cause`` (if set)
        and ``attempt`` (if > 1) in the envelope.
        """
        asked = self._asked(due)
        try:
            if transaction is not None:
                envelope: dict[str, Any] = {} if due["cause"] is None else {"cause": due["cause"]}
                if due["attempt"] > 1:
                    envelope["attempt"] = due["attempt"]
                asked["submitted"] = self._host.submit(asked["role"], transaction, envelope=envelope)
        finally:
            self._free(due)
        return asked

    async def failed(self, due: Due, error: Exception) -> Asked:
        """Handle an exception raised by an actor and release the lane.

        Applies ``RetryPolicy`` to schedule a retry or park and escalate the
        turn. Unclassified exceptions are treated as program faults: if a
        ``Fault`` callback is registered for the role, unassigns the actor and
        invokes it; otherwise re-raises *error*.
        """
        asked = self._asked(due)
        found, role = asked["protocol"], asked["role"]
        try:
            if isinstance(error, self._policy.failures):
                asked["failed"] = await self._failed(asked, error)
                return asked
            fault = self._faults.get((found, role))
            if fault is None:
                raise error
            # A fault of the actor's program, and whoever gave the actor takes it.  The turn is owed.
            self._withdraw((found, role))
            asked["failed"] = {"error": type(error).__name__, "why": str(error), "kind": "fault", "again": None}
            fault(error)
            return asked
        finally:
            self._free(due)

    def dropped(self, due: Due) -> None:
        """Abort an in-flight turn without writing to the log, release its lane, and re-queue it at the same attempt count."""
        key = self._lane(due)
        found, role, _ = key
        keys = self._keys(due["turn"])
        self._asked_at.pop(key, None)
        owed = self._again.pop(key, None)
        self._taken.discard(key)
        if (found, role) in self._actors:
            if due["attempt"] > 1:
                self._retries[key] = _Retry(time.monotonic(), found, role, keys, due["attempt"], due["cause"])
            else:
                self._first.appendleft((found, role, keys, due["cause"] if owed is None else owed[1]))
        self._woken.set()

    def _lane(self, due: Due) -> _Key:
        turn = due["turn"]
        return (turn["protocol"], turn["role"], canonical_json(self._keys(turn)))

    def _asked(self, due: Due) -> Asked:
        turn = due["turn"]
        return {"cause": due["cause"], "protocol": turn["protocol"], "role": turn["role"], "keys": self._keys(turn), "attempt": due["attempt"], "submitted": None, "failed": None}

    def _free(self, due: Due) -> None:
        """Release the lane for *due* and promote any queued follow-up turn to ``_first``."""
        key = self._lane(due)
        self._taken.discard(key)
        owed = self._again.pop(key, None)
        if owed is not None:
            keys, cause = owed
            self._first.append((key[0], key[1], keys, cause))
        # Whoever waits in ``due`` looks again: the lane may be owed a turn, and a turn that failed has its time.
        self._woken.set()

    async def _failed(self, asked: Asked, error: Exception) -> Failed:
        """Schedule a retry or park and escalate the failed turn in *asked* under ``_policy``."""
        policy, attempt = self._policy, asked["attempt"]
        kind = policy.kind(error)
        failed: Failed = {"error": type(error).__name__, "why": str(error), "kind": kind, "again": None}
        key = (asked["protocol"], asked["role"], canonical_json(asked["keys"]))
        if kind == "transient" and attempt < policy.attempts:
            failed["again"] = policy.wait(attempt)
            self._retries[key] = _Retry(time.monotonic() + failed["again"], asked["protocol"], asked["role"], asked["keys"], attempt + 1, asked["cause"])
            return failed
        parked: Parked = {
            "protocol": asked["protocol"],
            "role": asked["role"],
            "keys": asked["keys"],
            "cause": asked["cause"],
            "error": failed["error"],
            "why": failed["why"],
            "reason": "permanent" if kind == "permanent" else "exhausted",
            "attempts": attempt,
        }
        self._host.park(parked)
        # The log has the turn as parked after each change of the record that came while the ask was open: it is
        # not asked for those.  A change that comes from here on is a new turn.
        self._again.pop(key, None)
        await self._tell(parked)
        return failed

    async def _tell(self, parked: Parked) -> None:
        if self._escalate is not None:
            told = self._escalate(parked)
            if inspect.isawaitable(told):
                await told

    def _keys(self, turn: Turn) -> dict[str, Any]:
        """Extract the enactment's entry-key values from *turn*'s record (external keys from ``seed``, others from ``entry``)."""
        record = turn["record"]
        held = {**record["seed"], **record["entry"]}
        return {key: held[key] for key in self._entry_keys[turn["protocol"]]}
