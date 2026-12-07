"""SQLite-backed ``StateStore`` persisting host read-model state in a single file.

Table ``row`` stores one row per ``(protocol, role, enactment)`` with its JSON
record, ``open`` flag, and parked turn metadata; table ``mark`` stores the
single ``Mark`` row. Each ``write()`` commits rows and mark in one transaction.

Runs with ``PRAGMA synchronous = NORMAL`` rather than full fsync: because the
log is fsynced and authoritative, any lost tail writes are replayed on startup,
and the state can never outrun the durable log.

Files are tagged with ``APPLICATION_ID`` and ``FORM``; ``open()`` raises
``InvalidStateFileError`` if a file does not match both.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from tinderbox.host.state import Mark, Row

APPLICATION_ID = 0x544B5354
"""SQLite ``application_id`` identifying a Tinderbox host state file (ASCII ``"TKST"``)."""

FORM = 2
"""Schema format version stored in SQLite ``user_version``; ``open()`` raises ``InvalidStateFileError`` on mismatch."""

_TABLES = (
    # ``began`` preserves enactment creation order across row upserts.
    "CREATE TABLE row (began INTEGER PRIMARY KEY AUTOINCREMENT, protocol TEXT NOT NULL, role TEXT NOT NULL, enactment BLOB NOT NULL, "
    "record TEXT NOT NULL, open INTEGER NOT NULL, parked TEXT, parked_at INTEGER, UNIQUE (protocol, role, enactment))",
    # Partial indexes for startup scans: only open rows (enabled roles) and parked rows are queried.
    "CREATE INDEX open_rows ON row (protocol, role, began) WHERE open = 1",
    "CREATE INDEX parked_rows ON row (parked_at) WHERE parked_at IS NOT NULL",
    "CREATE TABLE protocol (hash TEXT PRIMARY KEY, body TEXT NOT NULL)",
    "CREATE TABLE mark (one INTEGER PRIMARY KEY CHECK (one = 1), offset INTEGER NOT NULL, digest TEXT, roles TEXT NOT NULL, delivered INTEGER NOT NULL)",
)

_COLUMNS = "protocol, role, enactment, record, open, parked, parked_at"

_NOT_SYNCED = "PRAGMA synchronous = NORMAL"
"""Relaxed sync pragma safe because the durable log can replay any lost state writes."""


class InvalidStateFileError(Exception):
    """Raised when a file is not a Tinderbox host state database or has an unsupported format version."""


class SqliteState:
    """SQLite-backed ``StateStore`` persisted in a single file.

    Use ``SqliteState.create`` to create a new state file and
    ``SqliteState.open`` to open an existing one.
    """

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._connection = connection
        self._lock = threading.RLock()
        self.path = path

    @classmethod
    def create(cls, path: str | Path) -> Self:
        file_path = Path(path)
        if file_path.exists():
            raise FileExistsError(f"{file_path} is there already")
        connection = cls._connect(file_path)
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute(_NOT_SYNCED)
        with connection:
            for statement in _TABLES:
                connection.execute(statement)
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version = {FORM}")
        return cls(connection, file_path)

    @classmethod
    def open(cls, path: str | Path) -> Self:
        file_path = Path(path)
        if not file_path.is_file():
            raise FileNotFoundError(f"{file_path} is not there")
        connection = cls._connect(file_path)
        try:
            (application,) = connection.execute("PRAGMA application_id").fetchone()
            (form,) = connection.execute("PRAGMA user_version").fetchone()
            connection.execute(_NOT_SYNCED)
        except sqlite3.DatabaseError as error:
            connection.close()
            raise InvalidStateFileError(f"{file_path} is not a database: {error}") from error
        if application != APPLICATION_ID or form != FORM:
            connection.close()
            raise InvalidStateFileError(f"{file_path} is not the state of a host, of form {FORM}")
        return cls(connection, file_path)

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        # Shared across threads; access is serialized by ``self._lock``.
        return sqlite3.connect(path, check_same_thread=False)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    # -- StateStore implementation -----------------------------------------------------

    def mark(self) -> Mark | None:
        with self._lock:
            found = self._connection.execute("SELECT offset, digest, roles, delivered FROM mark").fetchone()
        return None if found is None else Mark(offset=found[0], digest=found[1], roles=found[2], delivered=found[3])

    def get(self, protocol: str, role: str, enactment: bytes) -> Row | None:
        with self._lock:
            found = self._connection.execute(f"SELECT {_COLUMNS} FROM row WHERE protocol = ? AND role = ? AND enactment = ?", (protocol, role, enactment)).fetchone()
        return None if found is None else self._deserialize_row(found)

    def rows(self, protocol: str, role: str) -> list[Row]:
        with self._lock:
            found = self._connection.execute(f"SELECT {_COLUMNS} FROM row WHERE protocol = ? AND role = ? ORDER BY began", (protocol, role)).fetchall()
        return [self._deserialize_row(one) for one in found]

    def open_rows(self, protocol: str, role: str) -> list[Row]:
        with self._lock:
            found = self._connection.execute(f"SELECT {_COLUMNS} FROM row WHERE open = 1 AND protocol = ? AND role = ? ORDER BY began", (protocol, role)).fetchall()
        return [self._deserialize_row(one) for one in found]

    def parked(self) -> list[Row]:
        with self._lock:
            found = self._connection.execute(f"SELECT {_COLUMNS} FROM row WHERE parked_at IS NOT NULL ORDER BY parked_at").fetchall()
        return [self._deserialize_row(one) for one in found]

    def protocols(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            found = self._connection.execute("SELECT hash, body FROM protocol").fetchall()
        return {protocol_hash: json.loads(body) for protocol_hash, body in found}

    def has_rows(self, protocol: str) -> bool:
        with self._lock:
            found = self._connection.execute("SELECT 1 FROM row WHERE protocol = ? LIMIT 1", (protocol,)).fetchone()
        return found is not None

    def write(self, rows: Sequence[Row], mark: Mark, protocols: Sequence[tuple[str, Mapping[str, Any]]] = ()) -> None:
        values = [
            (row.protocol, row.role, row.enactment, json.dumps(row.record, ensure_ascii=False, separators=(",", ":")), int(row.open), self._dump_json(row.parked), row.parked_at)
            for row in rows
        ]
        protocol_values = [
            (protocol_hash, json.dumps(body, ensure_ascii=False, separators=(",", ":")))
            for protocol_hash, body in protocols
        ]
        with self._lock, self._connection as connection:
            if values:
                connection.executemany(
                    f"INSERT INTO row ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (protocol, role, enactment) DO UPDATE SET record = excluded.record, open = excluded.open, parked = excluded.parked, parked_at = excluded.parked_at",
                    values,
                )
            if protocol_values:
                connection.executemany(
                    "INSERT INTO protocol (hash, body) VALUES (?, ?) "
                    "ON CONFLICT (hash) DO UPDATE SET body = excluded.body",
                    protocol_values,
                )
            connection.execute(
                "INSERT INTO mark (one, offset, digest, roles, delivered) VALUES (1, ?, ?, ?, ?) "
                "ON CONFLICT (one) DO UPDATE SET offset = excluded.offset, digest = excluded.digest, roles = excluded.roles, delivered = excluded.delivered",
                (mark.offset, mark.digest, mark.roles, mark.delivered),
            )

    # -- Row serialization -------------------------------------------------------------

    @staticmethod
    def _dump_json(value: Any) -> str | None:
        return None if value is None else json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _deserialize_row(row: tuple[Any, ...]) -> Row:
        protocol, role, enactment, record, is_open, parked, parked_at = row
        return Row(protocol, role, bytes(enactment), json.loads(record), bool(is_open), None if parked is None else json.loads(parked), parked_at)


__all__ = ["APPLICATION_ID", "FORM", "InvalidStateFileError", "SqliteState"]
