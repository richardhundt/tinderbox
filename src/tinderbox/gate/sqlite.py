"""SQLite implementation of `GrantStore` backed by a single database file.

Uses two `WITHOUT ROWID` tables: `grants(role, scope)` and
`roles(protocol, role)`. The file belongs exclusively to this store; `create`
stamps `PRAGMA application_id` and `PRAGMA user_version`, and `open` raises
`InvalidGrantStoreError` if either does not match.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType
from typing import Self

APPLICATION_ID = 0x544B4754
"""SQLite `application_id` identifying a Tinderbox grant store (ASCII `TKGT`)."""

FORM = 2
"""Schema version stored in SQLite `user_version`; `open` rejects mismatches."""

_TABLES = (
    "CREATE TABLE grants (role TEXT NOT NULL, scope TEXT NOT NULL, PRIMARY KEY (role, scope)) WITHOUT ROWID",
    "CREATE TABLE roles (protocol TEXT NOT NULL, role TEXT NOT NULL, PRIMARY KEY (protocol, role)) WITHOUT ROWID",
)


class InvalidGrantStoreError(Exception):
    """Raised when a file is not a valid Tinderbox grant store or has an incompatible schema version."""


class SqliteGrantStore:
    """Thread-safe SQLite-backed `GrantStore`.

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
            raise InvalidGrantStoreError(f"{file_path} is not a database: {error}") from error
        if application != APPLICATION_ID or form != FORM:
            connection.close()
            raise InvalidGrantStoreError(f"{file_path} is not a grant store of form {FORM}")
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

    def grant(self, role: str, scope: str) -> None:
        with self._lock, self._connection as connection:
            connection.execute("INSERT OR IGNORE INTO grants VALUES (?, ?)", (role, scope))

    def revoke(self, role: str, scope: str) -> None:
        with self._lock, self._connection as connection:
            connection.execute("DELETE FROM grants WHERE role = ? AND scope = ?", (role, scope))

    def scopes(self, role: str) -> list[str]:
        with self._lock:
            return [scope for (scope,) in self._connection.execute("SELECT scope FROM grants WHERE role = ? ORDER BY scope", (role,))]

    def grants(self) -> list[tuple[str, str]]:
        with self._lock:
            return [(role, scope) for role, scope in self._connection.execute("SELECT role, scope FROM grants ORDER BY role, scope")]

    def learn(self, protocol: str, roles: Sequence[str]) -> None:
        with self._lock, self._connection as connection:
            connection.executemany("INSERT OR IGNORE INTO roles VALUES (?, ?)", [(protocol, role) for role in roles])

    def forget(self, protocol: str) -> None:
        with self._lock, self._connection as connection:
            connection.execute("DELETE FROM roles WHERE protocol = ?", (protocol,))

    def roles(self) -> list[tuple[str, str]]:
        with self._lock:
            return [(protocol, role) for protocol, role in self._connection.execute("SELECT protocol, role FROM roles ORDER BY protocol, role")]
