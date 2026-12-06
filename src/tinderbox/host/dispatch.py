"""Dispatch by the log: the dispatcher asks a role when an entry changes
the role's record and the role has a message enabled.

    an entry in the log -> the record of a role changes -> the role has a
    message enabled -> its actor is asked -> what it sends is an entry

Nothing polls.  The chain continues while entries arrive.  The chain
ends by itself in two cases: an entry changes a record and the role then
does not have a message enabled, or an actor returns ``None`` (Richard,
2026-12-02: "everything still runs by the log").

An **actor** acts as one role of one protocol.  It is a function from a
turn to a transaction, or to ``None`` for no move.  It is preferably a
coroutine function, and a plain function is accepted too.  A turn is for
one enactment: the message templates that the role can send now, and the
record of the role.

Dispatch decides when a role is asked.  It never decides whether a role
sends: a role that can send again after its own message is asked again,
for as long as the protocol lets it.  Dispatch does not begin an
enactment: a caller that begins one passes the opening transaction to
``Host.submit``.

A turn that **failed** is still owed an ask.  The dispatcher asks a turn
with a transient failure again under the policy.  It parks a turn with a
permanent failure, or with a transient failure that the policy gave up,
and tells the operator (``retries.py``).  The host writes an entry to the
log when a turn is parked, so a new dispatcher on the same log does not
ask that turn.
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
"""A function that takes a turn and returns a transaction, or ``None``.
The dispatcher awaits a coroutine function, and calls a plain function
directly on the event loop, so a plain function must not block for long.
The engine checks the transaction that an actor returns, and accepts or
refuses it."""

Registration = tuple[Protocol, str, Actor]
"""An actor as the caller passes it to ``Dispatcher``: the protocol, the
role, the function."""

Fault = Callable[[Exception], None]
"""A function that the dispatcher calls with a fault: an error that an
actor raised and that the policy does not name.  The caller that assigned
the actor passes this function, and learns of the fault through it.  The
dispatcher withdraws the actor before it calls this function."""


class Followed(Port):
    """What a dispatcher needs of the log that its host writes."""

    def read(self, start: int, limit: int) -> Sequence[Kept]: ...

    def end(self) -> int: ...

    def wait(self, offset: int, timeout: float) -> bool: ...


class Failed(TypedDict):
    """A turn that failed: the name of the class of the actor's error, the
    text of the error, and its kind.  ``again`` is the number of seconds
    until the actor is asked again.  ``again`` is ``None`` when the turn
    is parked, and for the kind ``fault``.  A fault means that the actor
    raised an error that the policy does not name; the dispatcher
    withdraws the actor, and asks the turn again when the role has an
    actor."""

    error: str
    why: str
    kind: Literal["transient", "permanent", "fault"]
    again: float | None


class Asked(TypedDict):
    """One ask of an actor.  ``cause`` is the offset of the entry that
    changed the record of the role.  ``cause`` is ``None`` for a role that
    had a message enabled when the dispatcher began, and for a turn that
    the operator released.  ``keys`` names the enactment by the value of
    each entry key.  ``attempt`` is 1, or more for a turn that failed
    before.  ``submitted`` is what ``Host.submit`` returned for the actor's
    transaction, or ``None`` when the actor returned ``None``.  ``failed``
    is ``None`` unless the turn failed."""

    cause: int | None
    protocol: str
    role: str
    keys: dict[str, Any]
    attempt: int
    submitted: Submitted | None
    failed: Failed | None


class Due(TypedDict):
    """A turn that is due: the turn with which the actor of its lane is
    asked, the offset of the entry that caused it (``None`` as for
    ``Asked``), and the number of this ask of the turn.  A **lane** is one
    role in one enactment.  A turn that ``due`` yields holds its lane
    until ``ended``, ``failed`` or ``dropped`` is called with it."""

    turn: Turn
    cause: int | None
    attempt: int


Escalate = Callable[[Parked], Awaitable[None] | None]
"""A function, given by the deployment, with which the dispatcher tells
the operator of a parked turn.  The dispatcher calls it when the turn is
parked, and a dispatcher that starts on a log in which the turn is parked
calls it again."""

_Key = tuple[str, str, bytes]
"""A role in an enactment: the protocol, the role, and the canonical JSON
of the entry keys."""


@dataclass
class _Retry:
    """A turn that failed and waits to be asked again.  The field
    ``due`` is the time of the next ask, on the monotonic clock."""

    due: float
    protocol: str
    role: str
    keys: dict[str, Any]
    attempt: int
    cause: int | None


class Dispatcher:
    """Asks the actors of one host as its log says.

    It decides which turn is due, and it records the result of each ask.
    It does not start an ``asyncio`` task: ``due`` yields the turns, and
    the caller that drives the dispatcher asks the actors.  ``run`` is the
    driver that asks one turn at a time; a runtime drives the dispatcher
    with a task for each ask (``docs/host.md``, "Lanes").

    A dispatcher begins when it is made: it notes the end of the log, and
    each role that has a message enabled then.  When it runs, it first asks
    those roles, once for each enactment.  After that it reads the log from
    where it began.  For each entry, it asks the role of the entry, for the
    enactment of the entry, when the role has a message enabled.  It keeps
    nothing that the log does not give again: a new dispatcher on the same
    log goes on.

    The dispatcher does not ask a role that has no actor here.  A
    transaction that somebody else submits for that role, for example a
    person at a form, is an entry like any other.

    ``assign`` gives a role its actor, and ``unassign`` takes the actor
    away, at any time.  An actor that is assigned while the dispatcher
    runs is asked each turn that its role is owed at that moment, so the
    order in which actors are assigned does not matter.

    *policy* says which errors of an actor count as a failed turn, of
    which kind, and how the dispatcher asks such a turn again.  An error
    that the policy does not name is a fault of the actor's program.  It
    propagates out of ``run``, unless the actor was given with a *fault*
    function to call.  The dispatcher calls *escalate* for each turn that
    is parked.  *actors* is the list of registrations that the dispatcher
    begins with.  *faults* maps the name of a protocol and a role to the
    function that the dispatcher calls for a fault of that role's actor in
    *actors*, like the *fault* argument of ``assign``.  ``parked`` lists the parked
    turns, and ``release`` has one of them asked again.  The log has both
    the parking and the release, so a dispatcher that starts on a log with
    a parked turn does not ask that turn, and tells the operator of it
    again.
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
        """Give *role* of *protocol* its actor, also while the dispatcher
        runs.  The actor is asked each turn that the role is owed now,
        once for each enactment, and from then on as the log says.  The
        dispatcher does not ask a turn that is parked, and tells the
        operator of it again.  A second actor for a role raises
        ``ValueError``.

        With *fault*, an error of the actor that the policy does not
        name does not propagate out of ``run``.  Instead the dispatcher
        withdraws the actor and calls *fault* with the error.  The turn
        stays owed."""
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
        """Take the actor of *role* of *protocol* away.  The dispatcher
        does not ask the role from now on.  A turn of the role that
        waited to be asked, including a turn that failed, is owed until
        the role has an actor again.  An ask that is under way runs to
        its end.  For a role with no actor, this method does nothing."""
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
        """The turns that are parked now, as the log has them."""
        return self._host.parked()

    def release(self, protocol: str, role: str, keys: Mapping[str, Any]) -> bool:
        """Release the parked turn of *role* in the enactment that *keys*
        names, so that it is asked again as a turn that did not fail
        before.  The host writes an entry for the release.  Return
        ``False`` when no such turn is parked."""
        if self._host.release(protocol, role, keys) is None:
            return False
        self._first.append((protocol, role, dict(keys), None))
        return True

    # -- which turn is due ---------------------------------------------------------------

    async def due(self, *, idle: float | None = 0.0) -> AsyncGenerator[Due]:
        """Yield each turn that is due, once, when its lane is free, in the
        order in which turns become due.  The caller asks the actor and
        then reports the result; ``answered`` does both.

        With *idle* of 0, the generator ends at the end of the log.  With a
        number of seconds, it ends when no entry arrives for that long.
        With ``None``, it does not end.  It does not end while a turn that
        failed waits to be asked again, or while a lane has an ask open.
        A caller that stops reading can call ``due`` again, and the new
        generator continues from where the old one stopped."""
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
        """Ask one turn at a time, in the order in which turns become due,
        and yield each ask as it is made.  It calls ``answered`` for each
        turn that ``due`` yields.  It is the driver for a host that has no
        runtime.  *idle* is as for ``due``."""
        async with aclosing(self.due(idle=idle)) as turns:
            async for due in turns:
                asked = await self.answered(due)
                if asked is not None:
                    yield asked

    async def _wait(self, seconds: float) -> bool:
        """Wait for an entry after the offset that the dispatcher has
        read up to, for *seconds* at most, and return whether there is
        something to do.  An actor that is
        assigned meanwhile ends the wait, because its role may be owed a
        turn."""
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

    def _after(self, kept: Kept) -> Due | None:
        """Return the turn that the log entry *kept* makes due, as a
        ``Due``: the turn of the entry's role in the entry's enactment.
        Return ``None`` when the role does not have an actor, when it does
        not have a message enabled, or when it was asked after the entry
        was written."""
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
        """Take the lane of *turn* and return the turn as a ``Due``.  When
        the lane already has an ask open, return ``None`` and remember the
        turn: ``due`` yields it once more after the open ask has ended,
        with the record as it is then."""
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
        """Ask the actor of the lane of *due*, and record the result: call
        ``ended`` with the actor's return value, or ``failed`` with the
        error that it raised.  Return ``None`` when the role no longer has
        an actor; the turn is then owed, and is asked when an actor is
        assigned.  When the ask is cancelled, call ``dropped``."""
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
        """The actor returned *transaction*, or ``None`` for no move.  The
        dispatcher submits the transaction with its cause in the envelope,
        and with the number of the ask when it is not the first.  The lane
        is free afterwards."""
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
        """The actor raised *error*.  Under the policy, the turn waits to
        be asked again, or the host parks it and the dispatcher tells the
        operator.  An error that the policy does not name is a fault of
        the actor's program.  When the actor was given with a *fault*
        function, the dispatcher withdraws the actor and calls that
        function with the error; otherwise it raises the error again.
        The lane is free afterwards."""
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
        """The ask of *due* was cut before its actor answered.  Nothing
        was written for the ask, the lane is free, and the turn is owed as
        it was: ``due`` yields it again, with the same number of its
        ask."""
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
        """Mark the lane of *due* as having no ask open.  A turn that
        became due for the lane meanwhile is owed now."""
        key = self._lane(due)
        self._taken.discard(key)
        owed = self._again.pop(key, None)
        if owed is not None:
            keys, cause = owed
            self._first.append((key[0], key[1], keys, cause))
        # Whoever waits in ``due`` looks again: the lane may be owed a turn, and a turn that failed has its time.
        self._woken.set()

    async def _failed(self, asked: Asked, error: Exception) -> Failed:
        """Handle the turn of *asked*, whose actor raised *error*: the turn
        waits to be asked again, or the host parks it and the dispatcher
        tells the operator."""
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
        """Return the values that name the enactment of *turn*: one for
        each entry key.  The turn's record holds an external key under
        ``seed`` and each other entry key under ``entry``."""
        record = turn["record"]
        held = {**record["seed"], **record["entry"]}
        return {key: held[key] for key in self._entry_keys[turn["protocol"]]}
