"""Dispatch by the log: a role is asked when an entry changes its record
and it has a message enabled.

    an entry in the log -> the record of a role changes -> the role has a
    message enabled -> its filler is asked -> what it sends is an entry

Nothing polls.  The chain goes on while entries come, and it ends by itself
when a record changes and nothing is enabled, or when a filler gives
nothing (Richard, 2026-12-02: "everything still runs by the log").

A **filler** fills one role of one protocol.  It is a function from a turn
to a transaction, or to ``None`` for no move; a coroutine function first,
and a plain function is taken too.  A turn is one enactment: the message
templates that the role can send now, and the record of the role.

Dispatch decides when a role is asked.  It never decides whether a role
sends: a role that can send again after its own message is asked again,
for as long as the protocol lets it.  It does not begin an enactment: who
begins one hands the opening transaction to ``Host.submit``.

A turn that **failed** is still owed an ask.  A transient failure is asked
again under the policy; a permanent one, and a transient one that the
policy gave up, is parked and the operator is told (``retries.py``).  That
a turn is parked is an entry in the log, which the host writes: a new
dispatcher on the same log does not ask it.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections import deque
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol as Port, TypedDict

from flint.model.identity import canonical_json
from flint.model.protocol import Protocol

from tinderbox.host.entries import FORM, Parked
from tinderbox.host.host import Host, Kept, Submitted, Turn
from tinderbox.host.retries import RetryPolicy

Filler = Callable[[Turn], Awaitable[Any] | Any]
"""A turn in; a transaction, or ``None``, out.  A coroutine function is
awaited; a plain function is called where it stands, so it must not wait
long.  What a filler returns is the engine's to judge."""

Registration = tuple[Protocol, str, Filler]
"""A filler as it is given: the protocol, the role, the function."""

Fault = Callable[[Exception], None]
"""How whoever gave a filler is told that it raised an error which the
policy does not name: a fault of the filler's program.  The dispatcher
has withdrawn the filler when it calls this."""


class Followed(Port):
    """What a dispatcher needs of the log that its host writes."""

    def read(self, start: int, limit: int) -> Sequence[Kept]: ...

    def end(self) -> int: ...

    def wait(self, offset: int, timeout: float) -> bool: ...


class Failed(TypedDict):
    """A turn that failed: the name of the class of the filler's error,
    what it says, and its kind.  ``again`` is the seconds until the filler
    is asked again; ``None`` when the turn is parked, and for a ``fault``:
    the filler raised an error that the policy does not name, it is
    withdrawn, and the turn is asked again when the role has a filler."""

    error: str
    why: str
    kind: Literal["transient", "permanent", "fault"]
    again: float | None


class Asked(TypedDict):
    """One time that a filler was asked.  ``cause`` is the offset of the
    entry that changed the record of the role; ``None`` for a role that had
    a message enabled when the dispatcher began, and for a turn that the
    operator released.  ``keys`` names the enactment: the value of each
    entry key.  ``attempt`` is 1, or more for a turn that failed before.
    ``submitted`` is what ``Host.submit`` gave for the transaction of the
    filler; ``None`` when the filler gave nothing.  ``failed`` is ``None``
    unless the turn failed."""

    cause: int | None
    protocol: str
    role: str
    keys: dict[str, Any]
    attempt: int
    submitted: Submitted | None
    failed: Failed | None


Escalate = Callable[[Parked], Awaitable[None] | None]
"""How the operator is told of a parked turn: a function that the
deployment gives.  It is called when the turn is parked, and again by a
dispatcher that starts on a log in which the turn is parked."""

_Key = tuple[str, str, bytes]
"""A role in an enactment: the protocol, the role, and the canonical JSON
of the entry keys."""


@dataclass
class _Retry:
    """A turn that failed and is asked again when ``due`` has come."""

    due: float
    protocol: str
    role: str
    keys: dict[str, Any]
    attempt: int
    cause: int | None


class Dispatcher:
    """Asks the fillers of one host as its log says.

    A dispatcher begins when it is made: it notes the end of the log, and
    each role that has a message enabled then.  When it runs, it first asks
    those roles, once for each enactment.  After that it reads the log from
    where it began: for each entry, the role of the entry is asked, for the
    enactment of the entry, when it has a message enabled.  It keeps
    nothing that the log does not give again: a new dispatcher on the same
    log goes on.

    A role with no filler here is not asked.  What somebody else submits
    for it, a person at a form for one, is an entry like any other.

    A role is given its filler, and the filler is taken away, at any
    time: ``fill`` and ``unfill``.  A filler that is given while the
    dispatcher runs is asked each turn that its role is owed then, so
    the order in which fillers come does not matter.

    *policy* says which errors of a filler are a failed turn, of which
    kind, and how such a turn is asked again.  An error that the policy
    does not name is a fault of the filler's program: it comes out of
    ``run``, unless the filler was given with a *fault* to call.  *escalate* is called for each turn that
    is parked.  *faults* has, by the name of a protocol and a role, what is
    called for a fault of a filler of *fillers*, as ``fill`` takes it.
    ``parked`` lists those turns, and ``release`` has one asked
    again.  Both are in the log: a dispatcher that starts on a log with a
    parked turn does not ask it, and tells the operator of it again.
    """

    def __init__(
        self,
        host: Host,
        log: Followed,
        fillers: Sequence[Registration],
        *,
        policy: RetryPolicy | None = None,
        escalate: Escalate | None = None,
        faults: Mapping[tuple[str, str], Fault] | None = None,
    ) -> None:
        self._host = host
        self._log = log
        self._policy = policy if policy is not None else RetryPolicy()
        self._escalate = escalate
        self._fillers: dict[tuple[str, str], Filler] = {}
        self._faults: dict[tuple[str, str], Fault] = {}
        self._entry_keys: dict[str, list[str]] = {}
        # For each enactment of a role, the end of the log when its filler was last asked.
        self._asked_at: dict[_Key, int] = {}
        self._retries: dict[_Key, _Retry] = {}
        self._cursor = log.end()
        # The roles whose parked turns the operator has not been told of since their filler came.
        self._untold: list[tuple[str, str]] = []
        self._first: deque[tuple[str, str, dict[str, Any]]] = deque()
        # Set when a filler is given, so that a wait for the next entry ends.
        self._woken = asyncio.Event()
        # The parked turns are read once for the fillers that the dispatcher begins with.
        parked_now = self._parked_now()
        for protocol, role, filler in fillers:
            self._give(protocol, role, filler, None, parked_now)
            if faults is not None and (protocol.name, role) in faults:
                self._faults[(protocol.content_hash, role)] = faults[(protocol.name, role)]

    # -- who fills a role --------------------------------------------------------------

    def fill(self, protocol: Protocol, role: str, filler: Filler, *, fault: Fault | None = None) -> None:
        """Give *role* of *protocol* its filler, also while the dispatcher
        runs.  The filler is asked each turn that the role is owed now,
        once for each enactment, and from then on as the log says.  A
        turn that is parked is not asked, and the operator is told of it
        again.  A second filler for a role is a ``ValueError``.

        With *fault*, an error of the filler that the policy does not
        name does not come out of ``run``: the filler is withdrawn and
        *fault* is called with the error.  The turn stays owed."""
        self._give(protocol, role, filler, fault, self._parked_now())

    def _parked_now(self) -> set[_Key]:
        return {(parked["protocol"], parked["role"], canonical_json(parked["keys"])) for parked in self._host.parked()}

    def _give(self, protocol: Protocol, role: str, filler: Filler, fault: Fault | None, parked_now: set[_Key]) -> None:
        if not isinstance(protocol, Protocol):
            raise ValueError(f"a filler is given for a protocol, not for {protocol!r}")
        if not callable(filler):
            raise ValueError(f"the filler of '{role}' of protocol '{protocol.name}' is not a function")
        key = (protocol.content_hash, role)
        if key in self._fillers:
            raise ValueError(f"'{role}' of protocol '{protocol.name}' has two fillers")
        self._fillers[key] = filler
        if fault is not None:
            self._faults[key] = fault
        self._entry_keys[protocol.content_hash] = sorted(protocol.entry_keys())
        for turn in self._host.turns(*key):
            if (*key, canonical_json(self._keys(turn))) not in parked_now:
                self._first.append((*key, self._keys(turn)))
        self._untold.append(key)
        self._woken.set()

    def unfill(self, protocol: Protocol, role: str) -> None:
        """Take the filler of *role* of *protocol* away.  The role is not
        asked from now on, and a turn of it that waited to be asked, a
        failed one too, is owed until the role has a filler again.  An
        ask that is under way is finished.  A role with no filler is
        left as it is."""
        self._withdraw((protocol.content_hash, role))

    def _withdraw(self, key: tuple[str, str]) -> None:
        self._fillers.pop(key, None)
        self._faults.pop(key, None)
        self._first = deque(owed for owed in self._first if (owed[0], owed[1]) != key)
        for waiting in [waiting for waiting in self._retries if (waiting[0], waiting[1]) == key]:
            del self._retries[waiting]
        self._untold = [untold for untold in self._untold if untold != key]

    # -- the operator ------------------------------------------------------------------

    def parked(self) -> list[Parked]:
        """The turns that are parked now, as the log has them."""
        return self._host.parked()

    def release(self, protocol: str, role: str, keys: Mapping[str, Any]) -> bool:
        """Have the parked turn of *role* in the enactment that *keys*
        names asked again, as a turn that did not fail before.  The host
        writes that it is released.  ``False`` when no such turn is
        parked."""
        if self._host.release(protocol, role, keys) is None:
            return False
        self._first.append((protocol, role, dict(keys)))
        return True

    # -- the run -----------------------------------------------------------------------

    async def run(self, *, idle: float | None = 0.0) -> AsyncGenerator[Asked]:
        """Ask as the log says, and give each ask as it is made.  With
        *idle* of 0 it ends at the end of the log; with a number of
        seconds, when no entry comes for that long; with ``None`` it does
        not end.  It does not end while a turn that failed waits to be
        asked again.  A caller that stops reading can call ``run`` again:
        it goes on from where it was."""
        while True:
            if len(self._untold) > 0:
                # The operator is told again of what the log has parked, and nobody has released, for each role that got a filler.
                untold, self._untold = self._untold, []
                for parked in self._host.parked():
                    if (parked["protocol"], parked["role"]) in untold:
                        await self._tell(parked)
                continue
            if len(self._first) > 0:
                found, role, keys = self._first.popleft()
                # A released turn of a role that has no filler now is owed: it is asked when a filler comes.
                turn = self._host.turn(found, role, keys) if (found, role) in self._fillers else None
                if turn is not None:
                    yield await self._ask(None, turn, 1)
                continue
            retry = self._due()
            if retry is not None:
                turn = self._host.turn(retry.protocol, retry.role, retry.keys)
                if turn is not None:
                    yield await self._ask(retry.cause, turn, retry.attempt)
                continue
            entries = self._log.read(self._cursor, 100)
            for kept in entries:
                self._cursor = kept.offset + 1
                asked = await self._after(kept)
                if asked is not None:
                    yield asked
            if len(entries) > 0:
                continue
            # Nothing to read.  The log's wait blocks, so it has a thread; the loop is free meanwhile.
            if len(self._retries) > 0:
                # An entry wakes the wait; else the time of a turn that failed comes.
                soonest = min(retry.due for retry in self._retries.values()) - time.monotonic()
                await self._wait(max(0.0, min(soonest, 1.0)))
            elif idle is None:
                await self._wait(1.0)
            elif idle <= 0 or not await self._wait(idle):
                return

    async def _wait(self, seconds: float) -> bool:
        """Wait for an entry after the cursor, for *seconds* at most, and
        say whether there is something to do.  A filler that is given
        meanwhile ends the wait: its role may be owed a turn."""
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
        """A turn that failed and whose time has come, taken from those
        that wait; the one that waited longest first."""
        now = time.monotonic()
        due = [(retry.due, key) for key, retry in self._retries.items() if retry.due <= now]
        return self._retries.pop(min(due)[1]) if len(due) > 0 else None

    async def _after(self, kept: Kept) -> Asked | None:
        """Ask the role of the entry *kept*, when it has a filler and a
        message enabled, and was not asked since the entry."""
        entry = kept.value
        if entry["form"] != FORM:
            return None  # an entry of a turn, parked or released, is not a message
        found, role = entry["message"]["protocol"], entry["role"]
        if (found, role) not in self._fillers:
            return None
        turn = self._host.turn(found, role, entry["message"]["keys"])
        if turn is None:
            return None
        if self._asked_at.get((found, role, canonical_json(self._keys(turn))), -1) > kept.offset:
            # The filler was asked with a record that had this entry already.
            return None
        return await self._ask(kept.offset, turn, 1)

    async def _ask(self, cause: int | None, turn: Turn, attempt: int) -> Asked:
        found, role, keys = turn["protocol"], turn["role"], self._keys(turn)
        key = (found, role, canonical_json(keys))
        if attempt == 1:
            # The record changed, or the operator released the turn: what failed before is of another turn.
            self._retries.pop(key, None)
        self._asked_at[key] = self._log.end()
        asked: Asked = {"cause": cause, "protocol": found, "role": role, "keys": keys, "attempt": attempt, "submitted": None, "failed": None}
        try:
            transaction = self._fillers[(found, role)](turn)
            if inspect.isawaitable(transaction):
                transaction = await transaction
        except self._policy.failures as error:
            asked["failed"] = await self._failed(asked, error)
            return asked
        except Exception as error:
            fault = self._faults.get((found, role))
            if fault is None:
                raise
            # A fault of the filler's program, and whoever gave the filler takes it.  The turn is owed.
            self._withdraw((found, role))
            asked["failed"] = {"error": type(error).__name__, "why": str(error), "kind": "fault", "again": None}
            fault(error)
            return asked
        if transaction is not None:
            envelope: dict[str, Any] = {} if cause is None else {"cause": cause}
            if attempt > 1:
                envelope["attempt"] = attempt
            asked["submitted"] = self._host.submit(role, transaction, envelope=envelope)
        return asked

    async def _failed(self, asked: Asked, error: Exception) -> Failed:
        """What becomes of the turn of *asked*, whose filler gave *error*:
        it waits to be asked again, or it is parked and the operator is
        told."""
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
        await self._tell(parked)
        return failed

    async def _tell(self, parked: Parked) -> None:
        if self._escalate is not None:
            told = self._escalate(parked)
            if inspect.isawaitable(told):
                await told

    def _keys(self, turn: Turn) -> dict[str, Any]:
        """What names the enactment of *turn*: the value of each entry key.
        An external key is in the seed, and each other entry key is under
        ``entry``."""
        record = turn["record"]
        held = {**record["seed"], **record["entry"]}
        return {key: held[key] for key in self._entry_keys[turn["protocol"]]}
