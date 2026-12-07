"""Keyed read-model state store indexing per-role enactment records beside the log.

The log is the time-ordered source of truth, whereas callers query the host by
enactment (for example, "what can ``support`` send in ``R-17`` now?"). Beside
the log, the host maintains one ``Row`` per ``(protocol, role, enactment)``
together with a ``Mark`` recording the log offset folded into the store. Rows
are written after the log entries that produced them and can be rebuilt from
the log if lost.

Example::

    state = SqliteState.create("desk.state")
    host = Host(log, roles, state)

The storage port is ``StateStore``. ``MemoryState`` stores rows in memory so a
host replays its log from offset 0 on each startup; ``SqliteState`` persists
them to a SQLite file so startup replays only entries received since the saved
mark. Contract rules are specified in ``docs/host.md`` and verified by
``tests/host/state_rules.py``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol as Port

from charter.engine.types import Record

from tinderbox.host.entries import Parked


@dataclass(frozen=True)
class Row:
    """Materialized state of a single role in a single enactment.

    Attributes:
        protocol: Protocol content hash.
        role: Role name.
        enactment: Canonical JSON bytes of the enactment's entry-key values.
        record: Complete ``charter`` record for the role.
        open: Whether the role had at least one enabled message when written.
        parked: Parked turn metadata if currently parked, else ``None``.
        parked_at: Log offset of the parking entry if parked, else ``None``.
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
    """Checkpoint describing the exact log position represented by the stored rows.

    Attributes:
        offset: Next log offset not yet folded into the store.
        digest: SHA-256 digest of the entry at ``offset - 1``, or ``None`` at
            offset 0. Used to verify that the state belongs to this log.
        roles: Canonical JSON representation of the host's ``(protocol, role)``
            set; prevents reusing state across hosts with different roles.
        delivered: Offset below which all local-to-local sends have been offered
            to their receiver. Equals ``offset`` unless the host stopped between
            a send and its local delivery (or mid-startup), in which case startup
            re-offers sends from ``delivered`` onward (already-delivered messages
            return ``"duplicate"``).
    """

    offset: int
    digest: str | None
    roles: str
    delivered: int


class StateMismatchError(Exception):
    """Raised when a state store does not match this host's log or role set.

    Raised if the stored roles differ, the state's offset is ahead of the log,
    or the digest of the entry before its mark does not match. The host refuses
    to rebuild automatically because a state ahead of its log indicates log
    loss; an operator who knows the state file is stale can delete it so the
    next startup rebuilds from the log.
    """


class StateStore(Port):
    """Storage protocol for keyed enactment rows and their log checkpoint ``Mark``."""

    def mark(self) -> Mark | None:
        """Return the stored ``Mark``, or ``None`` if the store has never been written (STATE-4)."""
        ...

    def get(self, protocol: str, role: str, enactment: bytes) -> Row | None:
        """Return the latest ``Row`` for *role* in *enactment*, or ``None`` if absent (STATE-1)."""
        ...

    def rows(self, protocol: str, role: str) -> list[Row]:
        """Return all rows for *role* in enactment creation order (STATE-2).

        Reads every row for the role.
        """
        ...

    def open_rows(self, protocol: str, role: str) -> list[Row]:
        """Return rows for *role* where ``open`` is ``True``, in enactment creation order (STATE-2).

        Must not scan closed rows.
        """
        ...

    def parked(self) -> list[Row]:
        """Return all rows with a parked turn, ordered by ``parked_at`` (STATE-2)."""
        ...

    def protocols(self) -> dict[str, dict[str, Any]]:
        """Return cached canonical protocol bodies keyed by content hash."""
        ...

    def has_rows(self, protocol: str) -> bool:
        """Return ``True`` if any enactment row exists for *protocol* hash."""
        ...

    def write(self, rows: Sequence[Row], mark: Mark, protocols: Sequence[tuple[str, Mapping[str, Any]]] = ()) -> None:
        """Atomically upsert *rows* and *protocols* and replace the stored mark with *mark* (STATE-3)."""
        ...

    def close(self) -> None:
        """Release any resources held by the store."""
        ...


class MemoryState:
    """In-memory ``StateStore`` implementation.

    A host initialized with a fresh ``MemoryState`` replays its log from offset 0.
    """

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, bytes], Row] = {}
        self._protocols: dict[str, dict[str, Any]] = {}
        self._mark: Mark | None = None

    def mark(self) -> Mark | None:
        return self._mark

    def get(self, protocol: str, role: str, enactment: bytes) -> Row | None:
        return self._rows.get((protocol, role, enactment))

    def rows(self, protocol: str, role: str) -> list[Row]:
        # Dict preserves insertion order, matching enactment creation order.
        return [row for row in self._rows.values() if row.protocol == protocol and row.role == role]

    def open_rows(self, protocol: str, role: str) -> list[Row]:
        return [row for row in self.rows(protocol, role) if row.open]

    def parked(self) -> list[Row]:
        return sorted((row for row in self._rows.values() if row.parked is not None), key=lambda row: row.parked_at or 0)

    def protocols(self) -> dict[str, dict[str, Any]]:
        return {key: dict(body) for key, body in self._protocols.items()}

    def has_rows(self, protocol: str) -> bool:
        return any(row.protocol == protocol for row in self._rows.values())

    def write(self, rows: Sequence[Row], mark: Mark, protocols: Sequence[tuple[str, Mapping[str, Any]]] = ()) -> None:
        for row in rows:
            # Copy each row so later caller mutations do not affect stored state.
            self._rows[row.key] = replace(row)
        for protocol_hash, body in protocols:
            self._protocols[protocol_hash] = dict(body)
        self._mark = mark

    def close(self) -> None:
        return None

    def __enter__(self) -> MemoryState:
        return self

    def __exit__(self, *given: object) -> None:
        self.close()


__all__ = ["Mark", "MemoryState", "Row", "StateMismatchError", "StateStore"]
