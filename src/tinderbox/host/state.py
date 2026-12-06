"""The state of a host: the record of each role in each enactment, kept
where it can be read by its key.

The log is the source of truth, and it is ordered by time.  A caller asks
a host about one enactment: "what can support send in R-17 now?".  So
beside the log the host keeps a row for each role in each enactment, with
that role's record, and the offset of the log that the rows are as of.
The rows are a read model.  The host writes them after the entry that
changed them, and it rebuilds a lost state from the log.

    state = SqliteState.create("desk.state")
    host = Host(log, roles, state)

The port is ``StateStore``.  ``MemoryState`` keeps the rows in the process,
so a host on it reads its log from the start each time.  ``SqliteState``
keeps them in a file, so a host on it reads only what the log has got
since.  The rules that each store follows are in ``docs/host.md``, and
``tests/host/state_rules.py`` tests a store against them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Protocol as Port

from flint.engine.types import Record

from tinderbox.host.entries import Parked


@dataclass(frozen=True)
class Row:
    """The state of one role in one enactment.

    ``enactment`` names the enactment as the host does: the canonical JSON
    of the value of each entry key.  ``record`` is flint-lang's record of
    the role, whole.  ``open`` says whether the role can send in the
    enactment now, as the engine decided when the row was written.
    ``parked`` is the turn that is parked, and ``parked_at`` is the offset
    of its entry in the log.
    """

    protocol: str
    role: str
    enactment: bytes
    record: Record
    open: bool
    parked: Parked | None = None
    parked_at: int | None = None

    @property
    def key(self) -> tuple[str, str, bytes]:
        return self.protocol, self.role, self.enactment


@dataclass(frozen=True)
class Mark:
    """What the rows are as of.

    ``offset`` is the offset of the next entry of the log, which the rows
    do not have yet.  ``digest`` is a digest of the entry before that
    offset, or ``None`` at the start of a log.  The host uses it to check
    that a state belongs to this log and not to another.  ``roles`` names
    the roles that the host takes, because the rows of a host with other
    roles are not the rows of this one.

    ``delivered`` is the offset below which each message that a role of
    the host sent was offered to its receiver, when that receiver is a
    role of the host too.  It equals ``offset`` unless the host stopped
    between a send and its delivery, or in the middle of its start.  The
    next start then offers the sends from ``delivered`` on again, and a
    receiver that already has a message returns ``duplicate``.
    """

    offset: int
    digest: str | None
    roles: str
    delivered: int


class StateDoesNotFit(Exception):
    """The state does not belong to this log and these roles.  It is of
    other roles, it is ahead of the log, or the entry before its mark is a
    different entry.

    The host raises this error and does not rebuild the state.  A state
    that is ahead of its log means that the log lost entries, and the log
    is the source of truth, so a host that quietly rebuilt the state would
    hide the loss.  An operator who knows that the state is the wrong one
    deletes it, and the next start rebuilds it from the log."""


class StateStore(Port):
    """Rows by their key, and the mark that they are as of."""

    def mark(self) -> Mark | None:
        """What the rows are as of; ``None`` for a store that was never
        written (STATE-4)."""
        ...

    def get(self, protocol: str, role: str, enactment: bytes) -> Row | None:
        """The row of *role* in *enactment*, as it was last written
        (STATE-1)."""
        ...

    def rows(self, protocol: str, role: str) -> list[Row]:
        """Every row of *role*, in the order in which the enactments
        began here (STATE-2).  It reads them all."""
        ...

    def open_rows(self, protocol: str, role: str) -> list[Row]:
        """The rows of *role* in which it can send now, in the same order
        (STATE-2).  It does not read any other row."""
        ...

    def parked(self) -> list[Row]:
        """The rows with a parked turn, in the order of ``parked_at``
        (STATE-2)."""
        ...

    def write(self, rows: Sequence[Row], mark: Mark) -> None:
        """Replace the row with the same key by each of *rows*, and the
        mark by *mark*.  The store writes all of it, or none of it
        (STATE-3)."""
        ...

    def close(self) -> None:
        """Close what the store holds open."""
        ...


class MemoryState:
    """Keeps the rows in the memory of the process, and nowhere else.  A
    host on a new ``MemoryState`` reads its log from the start."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, bytes], Row] = {}
        self._mark: Mark | None = None

    def mark(self) -> Mark | None:
        return self._mark

    def get(self, protocol: str, role: str, enactment: bytes) -> Row | None:
        return self._rows.get((protocol, role, enactment))

    def rows(self, protocol: str, role: str) -> list[Row]:
        # A dictionary keeps the order in which its keys were first put.
        return [row for row in self._rows.values() if row.protocol == protocol and row.role == role]

    def open_rows(self, protocol: str, role: str) -> list[Row]:
        return [row for row in self.rows(protocol, role) if row.open]

    def parked(self) -> list[Row]:
        return sorted((row for row in self._rows.values() if row.parked is not None), key=lambda row: row.parked_at or 0)

    def write(self, rows: Sequence[Row], mark: Mark) -> None:
        for row in rows:
            # A copy: what the caller does with its row afterwards is not in the store.
            self._rows[row.key] = replace(row)
        self._mark = mark

    def close(self) -> None:
        return None

    def __enter__(self) -> MemoryState:
        return self

    def __exit__(self, *given: object) -> None:
        self.close()


__all__ = ["Mark", "MemoryState", "Row", "StateDoesNotFit", "StateStore"]
