"""Dispatch by the log: a role is asked when an entry changes its record
and it has a message enabled.

    an entry in the log -> the record of a role changes -> the role has a
    message enabled -> its filler is asked -> what it sends is an entry

Nothing polls.  The chain goes on while entries come, and it ends by itself
when a record changes and nothing is enabled, or when a filler gives
nothing (Richard, 2026-12-02: "everything still runs by the log").

A **filler** fills one role of one protocol.  It is a function from a turn
to a transaction, or to ``None`` for no move.  A turn is one enactment: the
message templates that the role can send now, and the record of the role.

Dispatch decides when a role is asked.  It never decides whether a role
sends: a role that can send again after its own message is asked again,
for as long as the protocol lets it.  It does not begin an enactment: who
begins one hands the opening transaction to ``Host.submit``.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator, Sequence
from typing import Any, Protocol as Port, TypedDict

from flint.model.identity import canonical_json
from flint.model.protocol import Protocol

from tinderbox.host.host import Host, Kept, Submitted, Turn

Filler = Callable[[Turn], Any]
"""A turn in; a transaction, or ``None``, out.  What it returns is the
engine's to judge."""

Registration = tuple[Protocol, str, Filler]
"""A filler as it is given: the protocol, the role, the function."""


class Followed(Port):
    """What a dispatcher needs of the log that its host writes."""

    def read(self, start: int, limit: int) -> Sequence[Kept]: ...

    def end(self) -> int: ...

    def wait(self, offset: int, timeout: float) -> bool: ...


class Asked(TypedDict):
    """One time that a filler was asked.  ``cause`` is the offset of the
    entry that changed the record of the role; ``None`` for a role that had
    a message enabled when the dispatcher began.  ``keys`` names the
    enactment: the value of each entry key.  ``submitted`` is what
    ``Host.submit`` gave for the transaction of the filler; ``None`` when
    the filler gave nothing."""

    cause: int | None
    protocol: str
    role: str
    keys: dict[str, Any]
    submitted: Submitted | None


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
    """

    def __init__(self, host: Host, log: Followed, fillers: Sequence[Registration]) -> None:
        self._host = host
        self._log = log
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
        self._asked_at: dict[tuple[str, str, bytes], int] = {}
        self._cursor = log.end()
        self._first: deque[tuple[str, str, dict[str, Any]]] = deque()
        for found, role in self._fillers:
            for turn in host.turns(found, role):
                self._first.append((found, role, self._keys(turn)))

    def run(self, *, idle: float | None = 0.0) -> Iterator[Asked]:
        """Ask as the log says, and give each ask as it is made.  With
        *idle* of 0 it ends at the end of the log; with a number of
        seconds, when no entry comes for that long; with ``None`` it does
        not end.  A caller that stops reading can call ``run`` again: it
        goes on from where it was."""
        while len(self._first) > 0:
            found, role, keys = self._first.popleft()
            turn = self._host.turn(found, role, keys)
            if turn is not None:
                yield self._ask(None, turn)
        while True:
            entries = self._log.read(self._cursor, 100)
            if len(entries) == 0:
                if idle is None:
                    self._log.wait(self._cursor, 1.0)
                elif idle <= 0 or not self._log.wait(self._cursor, idle):
                    return
                continue
            for kept in entries:
                self._cursor = kept.offset + 1
                asked = self._after(kept)
                if asked is not None:
                    yield asked

    def _after(self, kept: Kept) -> Asked | None:
        """Ask the role of the entry *kept*, when it has a filler and a
        message enabled, and was not asked since the entry."""
        entry = kept.value
        found, role = entry["message"]["protocol"], entry["role"]
        if (found, role) not in self._fillers:
            return None
        turn = self._host.turn(found, role, entry["message"]["keys"])
        if turn is None:
            return None
        if self._asked_at.get((found, role, canonical_json(self._keys(turn))), -1) > kept.offset:
            # The filler was asked with a record that had this entry already.
            return None
        return self._ask(kept.offset, turn)

    def _ask(self, cause: int | None, turn: Turn) -> Asked:
        found, role, keys = turn["protocol"], turn["role"], self._keys(turn)
        self._asked_at[(found, role, canonical_json(keys))] = self._log.end()
        transaction = self._fillers[(found, role)](turn)
        submitted = None
        if transaction is not None:
            submitted = self._host.submit(role, transaction, envelope={} if cause is None else {"cause": cause})
        return {"cause": cause, "protocol": found, "role": role, "keys": keys, "submitted": submitted}

    def _keys(self, turn: Turn) -> dict[str, Any]:
        """What names the enactment of *turn*: the value of each entry key.
        An external key is in the seed, and each other entry key is under
        ``entry``."""
        record = turn["record"]
        held = {**record["seed"], **record["entry"]}
        return {key: held[key] for key in self._entry_keys[turn["protocol"]]}
