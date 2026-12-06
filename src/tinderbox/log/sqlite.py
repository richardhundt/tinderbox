"""A log in one SQLite file."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from tinderbox.log.port import Entry, text_of, whole

APPLICATION_ID = 0x464C4C47
"""The ``application_id`` that marks a SQLite file as a log of this
package: the letters FLLG."""

FORM = 1
"""The format version of the file, stored as its ``user_version``."""

_SCHEMA = (
    "CREATE TABLE entry (offset INTEGER PRIMARY KEY, value TEXT NOT NULL) STRICT",
    "CREATE TRIGGER entry_never_changes BEFORE UPDATE ON entry "
    "BEGIN SELECT RAISE(ABORT, 'an entry of a log never changes'); END",
    "CREATE TRIGGER entry_is_never_removed BEFORE DELETE ON entry "
    "BEGIN SELECT RAISE(ABORT, 'an entry of a log is never removed'); END",
    f"PRAGMA application_id = {APPLICATION_ID}",
    f"PRAGMA user_version = {FORM}",
)

_END = "SELECT COALESCE(MAX(offset) + 1, 0) FROM entry"

_DURABLE = "PRAGMA synchronous = FULL"
"""The pragma that the log sets on each connection, so that a commit
returns only after the operating system has synced the entry to the
file."""


class NotALog(Exception):
    """Raised when a file is not a log of this package, or when it has a
    different format version."""


class SqliteLog:
    """A log in one SQLite file.  ``SqliteLog.create`` creates a new file,
    and ``SqliteLog.open`` opens an existing one.  ``create`` does not open
    an existing file, and ``open`` does not create a missing one.  Several
    threads can use one log, and several processes can each open the same
    file."""

    def __init__(self, connection: sqlite3.Connection, path: Path, poll: float) -> None:
        self._connection = connection
        self._changed = threading.Condition()
        self._poll = poll
        self.path = path

    @classmethod
    def create(cls, path: str | os.PathLike[str], *, poll: float = 0.05) -> Self:
        """Create a new, empty log at *path*.  Raise ``FileExistsError``
        when a file already exists at *path* (LOG-10)."""
        where = Path(path)
        with open(where, "x"):
            pass
        connection = cls._connect(where)
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute(_DURABLE)
        connection.execute("BEGIN")
        for statement in _SCHEMA:
            connection.execute(statement)
        connection.execute("COMMIT")
        return cls(connection, where, poll)

    @classmethod
    def open(cls, path: str | os.PathLike[str], *, poll: float = 0.05) -> Self:
        """Open the log at *path*.  Raise ``FileNotFoundError`` when there is
        no file at *path*, and ``NotALog`` when the file is not a log
        (LOG-10)."""
        where = Path(path)
        if not where.is_file():
            raise FileNotFoundError(f"no log at {where}")
        connection = cls._connect(where)
        try:
            connection.execute(_DURABLE)
            (application,) = connection.execute("PRAGMA application_id").fetchone()
            (form,) = connection.execute("PRAGMA user_version").fetchone()
        except sqlite3.DatabaseError as error:
            connection.close()
            raise NotALog(f"{where} is not a log: {error}") from error
        if application != APPLICATION_ID or form != FORM:
            connection.close()
            raise NotALog(f"{where} is not a log of form {FORM}")
        return cls(connection, where, poll)

    @staticmethod
    def _connect(where: Path) -> sqlite3.Connection:
        """Return a connection to the existing file at *where*.  Each
        statement runs in a transaction of its own, except the statements
        inside a transaction that this class opens.  The connection has not
        read the file yet."""
        return sqlite3.connect(
            f"{where.resolve().as_uri()}?mode=rw",
            uri=True,
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )

    def append(self, value: Any) -> int:
        text = text_of(value)
        with self._changed:
            connection = self._connection
            connection.execute("BEGIN IMMEDIATE")
            try:
                (offset,) = connection.execute(_END).fetchone()
                connection.execute("INSERT INTO entry (offset, value) VALUES (?, ?)", (offset, text))
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            self._changed.notify_all()
        return offset

    def read(self, start: int, limit: int) -> list[Entry]:
        whole("start", start, 0)
        whole("limit", limit, 1)
        with self._changed:
            rows = self._connection.execute(
                "SELECT offset, value FROM entry WHERE offset >= ? ORDER BY offset LIMIT ?", (start, limit)
            ).fetchall()
        return [Entry(offset, json.loads(text)) for offset, text in rows]

    def end(self) -> int:
        with self._changed:
            (end,) = self._connection.execute(_END).fetchone()
        return end

    def wait(self, offset: int, timeout: float) -> bool:
        """An append through this object wakes the wait at once.  The wait
        sees an append by another process at its next poll, and the polls
        are ``poll`` seconds apart."""
        whole("offset", offset, 0)
        deadline = time.monotonic() + timeout
        with self._changed:
            while True:
                (end,) = self._connection.execute(_END).fetchone()
                if end > offset:
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._changed.wait(min(remaining, self._poll))

    def close(self) -> None:
        """Close the file.  The log cannot be used after this call."""
        with self._changed:
            self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.close()
