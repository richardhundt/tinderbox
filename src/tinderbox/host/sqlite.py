"""The state of a host in one SQLite file.

The table ``row`` has a row for each role in an enactment: its record as
JSON, whether the role can send now, and its parked turn.  The table
``mark`` has the single mark that the rows are as of.  A write of rows and
the mark is one transaction.

The store does not sync the file at each write.  It does not need to,
because the log is synced, and a state that is behind its log is caught
up from the log.  A state cannot be ahead of a log that is synced.

The file belongs to this store alone.  ``create`` marks the file with
``APPLICATION_ID``, and ``open`` raises ``NotAState`` for a file that
does not have that mark.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from tinderbox.host.state import Mark, Row

APPLICATION_ID = 0x544B5354
"""Marks a file as the state of a host of Tinderbox ("TKST")."""

FORM = 1
"""The form of the tables.  ``open`` raises ``NotAState`` for a file of
another form."""

_TABLES = (
    # ``began`` keeps the order in which the enactments began here; a row that is written again keeps its own.
    "CREATE TABLE row (began INTEGER PRIMARY KEY AUTOINCREMENT, protocol TEXT NOT NULL, role TEXT NOT NULL, enactment BLOB NOT NULL, "
    "record TEXT NOT NULL, open INTEGER NOT NULL, parked TEXT, parked_at INTEGER, UNIQUE (protocol, role, enactment))",
    # Only the rows in which a role can send, and only the rows with a parked turn: a host that starts reads no other.
    "CREATE INDEX open_rows ON row (protocol, role, began) WHERE open = 1",
    "CREATE INDEX parked_rows ON row (parked_at) WHERE parked_at IS NOT NULL",
    "CREATE TABLE mark (one INTEGER PRIMARY KEY CHECK (one = 1), offset INTEGER NOT NULL, digest TEXT, roles TEXT NOT NULL, delivered INTEGER NOT NULL)",
)

_COLUMNS = "protocol, role, enactment, record, open, parked, parked_at"

_NOT_SYNCED = "PRAGMA synchronous = NORMAL"
"""The log is the durable store, so a state that loses its last writes
is caught up from the log."""


class NotAState(Exception):
    """The file is not the state of a host of Tinderbox, or it is of
    another form."""


class SqliteState:
    """The state of a host in the SQLite file at a path.  ``create`` makes
    the file, and ``open`` opens a file that ``create`` made."""

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._connection = connection
        self._lock = threading.RLock()
        self.path = path

    @classmethod
    def create(cls, path: str | Path) -> Self:
        where = Path(path)
        if where.exists():
            raise FileExistsError(f"{where} is there already")
        connection = cls._connect(where)
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute(_NOT_SYNCED)
        with connection:
            for statement in _TABLES:
                connection.execute(statement)
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version = {FORM}")
        return cls(connection, where)

    @classmethod
    def open(cls, path: str | Path) -> Self:
        where = Path(path)
        if not where.is_file():
            raise FileNotFoundError(f"{where} is not there")
        connection = cls._connect(where)
        try:
            (application,) = connection.execute("PRAGMA application_id").fetchone()
            (form,) = connection.execute("PRAGMA user_version").fetchone()
            connection.execute(_NOT_SYNCED)
        except sqlite3.DatabaseError as error:
            connection.close()
            raise NotAState(f"{where} is not a database: {error}") from error
        if application != APPLICATION_ID or form != FORM:
            connection.close()
            raise NotAState(f"{where} is not the state of a host, of form {FORM}")
        return cls(connection, where)

    @staticmethod
    def _connect(where: Path) -> sqlite3.Connection:
        # One connection, for any thread; the lock keeps one call at a time.
        return sqlite3.connect(where, check_same_thread=False)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    # -- the port ----------------------------------------------------------------------

    def mark(self) -> Mark | None:
        with self._lock:
            found = self._connection.execute("SELECT offset, digest, roles, delivered FROM mark").fetchone()
        return None if found is None else Mark(offset=found[0], digest=found[1], roles=found[2], delivered=found[3])

    def get(self, protocol: str, role: str, enactment: bytes) -> Row | None:
        with self._lock:
            found = self._connection.execute(f"SELECT {_COLUMNS} FROM row WHERE protocol = ? AND role = ? AND enactment = ?", (protocol, role, enactment)).fetchone()
        return None if found is None else self._row(found)

    def rows(self, protocol: str, role: str) -> list[Row]:
        with self._lock:
            found = self._connection.execute(f"SELECT {_COLUMNS} FROM row WHERE protocol = ? AND role = ? ORDER BY began", (protocol, role)).fetchall()
        return [self._row(one) for one in found]

    def open_rows(self, protocol: str, role: str) -> list[Row]:
        with self._lock:
            found = self._connection.execute(f"SELECT {_COLUMNS} FROM row WHERE open = 1 AND protocol = ? AND role = ? ORDER BY began", (protocol, role)).fetchall()
        return [self._row(one) for one in found]

    def parked(self) -> list[Row]:
        with self._lock:
            found = self._connection.execute(f"SELECT {_COLUMNS} FROM row WHERE parked_at IS NOT NULL ORDER BY parked_at").fetchall()
        return [self._row(one) for one in found]

    def write(self, rows: Sequence[Row], mark: Mark) -> None:
        values = [
            (row.protocol, row.role, row.enactment, json.dumps(row.record, ensure_ascii=False, separators=(",", ":")), int(row.open), self._text(row.parked), row.parked_at)
            for row in rows
        ]
        with self._lock, self._connection as connection:
            connection.executemany(
                f"INSERT INTO row ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (protocol, role, enactment) DO UPDATE SET record = excluded.record, open = excluded.open, parked = excluded.parked, parked_at = excluded.parked_at",
                values,
            )
            connection.execute(
                "INSERT INTO mark (one, offset, digest, roles, delivered) VALUES (1, ?, ?, ?, ?) "
                "ON CONFLICT (one) DO UPDATE SET offset = excluded.offset, digest = excluded.digest, roles = excluded.roles, delivered = excluded.delivered",
                (mark.offset, mark.digest, mark.roles, mark.delivered),
            )

    # -- a row as the table has it -----------------------------------------------------

    @staticmethod
    def _text(value: Any) -> str | None:
        return None if value is None else json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _row(found: tuple[Any, ...]) -> Row:
        protocol, role, enactment, record, is_open, parked, parked_at = found
        return Row(protocol, role, bytes(enactment), json.loads(record), bool(is_open), None if parked is None else json.loads(parked), parked_at)


__all__ = ["APPLICATION_ID", "FORM", "NotAState", "SqliteState"]
