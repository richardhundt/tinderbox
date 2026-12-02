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


class Followed(Port):
    """What a dispatcher needs of the log that its host writes."""

    def read(self, start: int, limit: int) -> Sequence[Kept]: ...

    def end(self) -> int: ...

    def wait(self, offset: int, timeout: float) -> bool: ...


class Failed(TypedDict):
    """A turn that failed: the name of the class of the filler's error,
    what it says, and its kind.  ``again`` is the seconds until the filler
    is asked again; ``None`` when the turn is parked."""

    error: str
    why: str
    kind: Literal["transient", "permanent"]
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

    *policy* says which errors of a filler are a failed turn, of which
    kind, and how such a turn is asked again.  With none, each error of a
    filler comes out of ``run``.  *escalate* is called for each turn that
    is parked.  ``parked`` lists those turns, and ``release`` has one asked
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
    ) -> None:
        self._host = host
        self._log = log
        self._policy = policy if policy is not None else RetryPolicy()
        self._escalate = escalate
        self._fillers: dict[tuple[str, str], Filler] = {}
        self._entry_keys: dict[str, list[str]] = {}
        for protocol, role, filler in fillers:
            if not isinstance(protocol, Protocol):
                raise ValueError(f"a filler is given for a protocol, not for {protocol!r}")
            if not callable(filler):
                raise ValueError(f"the filler of '{role}' of protocol '{protocol.name}' is not a function")
            if (protocol.content_hash, role) in self._fillers:
                raise ValueError(f"'{role}' of protocol '{protocol.name}' has two fillers")
            host.records(protocol.content_hash, role)  # the host takes the role, or this is an error
            self._fillers[(protocol.content_hash, role)] = filler
            self._entry_keys[protocol.content_hash] = sorted(protocol.entry_keys())
        # For each enactment of a role, the end of the log when its filler was last asked.
        self._asked_at: dict[_Key, int] = {}
        self._retries: dict[_Key, _Retry] = {}
        self._cursor = log.end()
        self._told_at_start = False
        parked_now = {(parked["protocol"], parked["role"], canonical_json(parked["keys"])) for parked in host.parked()}
        self._first: deque[tuple[str, str, dict[str, Any]]] = deque()
        for found, role in self._fillers:
            for turn in host.turns(found, role):
                if (found, role, canonical_json(self._keys(turn))) not in parked_now:
                    self._first.append((found, role, self._keys(turn)))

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
        if not self._told_at_start:
            # The operator is told again of what the log has parked and nobody has released.
            self._told_at_start = True
            for parked in self._host.parked():
                if (parked["protocol"], parked["role"]) in self._fillers:
                    await self._tell(parked)
        while True:
            if len(self._first) > 0:
                found, role, keys = self._first.popleft()
                turn = self._host.turn(found, role, keys)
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
                await asyncio.to_thread(self._log.wait, self._cursor, max(0.0, min(soonest, 1.0)))
            elif idle is None:
                await asyncio.to_thread(self._log.wait, self._cursor, 1.0)
            elif idle <= 0 or not await asyncio.to_thread(self._log.wait, self._cursor, idle):
                return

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
