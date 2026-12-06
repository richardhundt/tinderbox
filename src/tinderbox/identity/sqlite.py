"""A principal store in one SQLite file.

Two tables: ``principals`` and ``bindings``.  The file holds only the hash
of each key, and it does not hold any token.

The file belongs to this store alone.  ``create`` marks the file as a
principal store, and ``open`` raises ``NotAPrincipalStore`` for a file
without that mark.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from types import TracebackType
from typing import Self

APPLICATION_ID = 0x544B4944
"""The ``application_id`` that marks a file as a principal store of
Tinderbox ("TKID")."""

FORM = 1
"""The format version of the tables.  ``open`` refuses a file with
another format version."""

_TABLES = (
    "CREATE TABLE principals (name TEXT PRIMARY KEY, key TEXT NOT NULL) WITHOUT ROWID",
    "CREATE TABLE bindings (name TEXT NOT NULL, role TEXT NOT NULL, PRIMARY KEY (name, role)) WITHOUT ROWID",
)


class NotAPrincipalStore(Exception):
    """Raised when a file is not a principal store of Tinderbox, or when it
    has a different format version."""


class SqlitePrincipalStore:
    """A principal store in the SQLite file at a path.  ``create`` creates
    the file, and ``open`` opens a file that ``create`` created."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self._lock = threading.RLock()

    @classmethod
    def create(cls, path: str | Path) -> Self:
        where = Path(path)
        if where.exists():
            raise FileExistsError(f"{where} is there already")
        connection = cls._connect(where)
        connection.execute("PRAGMA journal_mode = WAL")
        with connection:
            for statement in _TABLES:
                connection.execute(statement)
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version = {FORM}")
        return cls(connection)

    @classmethod
    def open(cls, path: str | Path) -> Self:
        where = Path(path)
        if not where.is_file():
            raise FileNotFoundError(f"{where} is not there")
        connection = cls._connect(where)
        try:
            (application,) = connection.execute("PRAGMA application_id").fetchone()
            (form,) = connection.execute("PRAGMA user_version").fetchone()
        except sqlite3.DatabaseError as error:
            connection.close()
            raise NotAPrincipalStore(f"{where} is not a database: {error}") from error
        if application != APPLICATION_ID or form != FORM:
            connection.close()
            raise NotAPrincipalStore(f"{where} is not a principal store of form {FORM}")
        return cls(connection)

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

    # -- principals --------------------------------------------------------------------

    def put(self, name: str, key: str) -> None:
        with self._lock, self._connection as connection:
            connection.execute("INSERT INTO principals VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET key = excluded.key", (name, key))

    def key(self, name: str) -> str | None:
        with self._lock:
            row = self._connection.execute("SELECT key FROM principals WHERE name = ?", (name,)).fetchone()
            return None if row is None else row[0]

    def remove(self, name: str) -> None:
        with self._lock, self._connection as connection:
            for table in ("principals", "bindings"):
                connection.execute(f"DELETE FROM {table} WHERE name = ?", (name,))

    def principals(self) -> list[str]:
        with self._lock:
            return [name for (name,) in self._connection.execute("SELECT name FROM principals ORDER BY name")]

    # -- roles -------------------------------------------------------------------------

    def bind(self, name: str, role: str) -> None:
        with self._lock, self._connection as connection:
            connection.execute("INSERT OR IGNORE INTO bindings VALUES (?, ?)", (name, role))

    def unbind(self, name: str, role: str) -> None:
        with self._lock, self._connection as connection:
            connection.execute("DELETE FROM bindings WHERE name = ? AND role = ?", (name, role))

    def roles(self, name: str) -> list[str]:
        with self._lock:
            return [role for (role,) in self._connection.execute("SELECT role FROM bindings WHERE name = ? ORDER BY role", (name,))]
