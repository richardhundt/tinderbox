"""SQLite implementation of `PrincipalStore` backed by a single database file.

Uses two `WITHOUT ROWID` tables: `principals(name, key)` (storing only key
hashes, never tokens) and `bindings(name, role)`. The file belongs exclusively
to this store; `create` stamps `PRAGMA application_id` and
`PRAGMA user_version`, and `open` raises `InvalidPrincipalStoreError` if either does
not match.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from types import TracebackType
from typing import Self

APPLICATION_ID = 0x544B4944
"""SQLite `application_id` identifying a Tinderbox principal store (ASCII `TKID`)."""

FORM = 1
"""Schema version stored in SQLite `user_version`; `open` rejects mismatches."""

_TABLES = (
    "CREATE TABLE principals (name TEXT PRIMARY KEY, key TEXT NOT NULL) WITHOUT ROWID",
    "CREATE TABLE bindings (name TEXT NOT NULL, role TEXT NOT NULL, PRIMARY KEY (name, role)) WITHOUT ROWID",
)


class InvalidPrincipalStoreError(Exception):
    """Raised when a file is not a valid Tinderbox principal store or has an incompatible schema version."""


class SqlitePrincipalStore:
    """Thread-safe SQLite-backed `PrincipalStore`.

    Use `create` to initialize a new WAL-mode database file and `open` to load
    an existing one.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self._lock = threading.RLock()

    @classmethod
    def create(cls, path: str | Path) -> Self:
        file_path = Path(path)
        if file_path.exists():
            raise FileExistsError(f"{file_path} is there already")
        connection = cls._connect(file_path)
        connection.execute("PRAGMA journal_mode = WAL")
        with connection:
            for statement in _TABLES:
                connection.execute(statement)
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version = {FORM}")
        return cls(connection)

    @classmethod
    def open(cls, path: str | Path) -> Self:
        file_path = Path(path)
        if not file_path.is_file():
            raise FileNotFoundError(f"{file_path} is not there")
        connection = cls._connect(file_path)
        try:
            (application,) = connection.execute("PRAGMA application_id").fetchone()
            (form,) = connection.execute("PRAGMA user_version").fetchone()
        except sqlite3.DatabaseError as error:
            connection.close()
            raise InvalidPrincipalStoreError(f"{file_path} is not a database: {error}") from error
        if application != APPLICATION_ID or form != FORM:
            connection.close()
            raise InvalidPrincipalStoreError(f"{file_path} is not a principal store of form {FORM}")
        return cls(connection)

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        # Share one connection across threads, serialized by self._lock.
        return sqlite3.connect(path, check_same_thread=False)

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
