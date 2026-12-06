"""SQLite-backed implementation of the ``Log`` protocol."""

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
"""SQLite ``application_id`` identifying a Tinderbox log file (ASCII ``"FLLG"``)."""

FORM = 1
"""Schema format version stored in SQLite ``user_version``."""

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
"""SQLite pragma applied to every connection so commits fsync before returning."""


class NotALog(Exception):
    """Raised when a file is not a Tinderbox log or has an unsupported format version."""


class SqliteLog:
    """Durable append-only log stored in a single SQLite file.

    Use ``SqliteLog.create`` for a new file (fails if the file exists) and
    ``SqliteLog.open`` for an existing one (fails if the file is missing).
    Thread-safe on a single instance and safe for concurrent access across
    multiple processes opening the same file.
    """

    def __init__(self, connection: sqlite3.Connection, path: Path, poll: float) -> None:
        self._connection = connection
        self._changed = threading.Condition()
        self._poll = poll
        self.path = path

    @classmethod
    def create(cls, path: str | os.PathLike[str], *, poll: float = 0.05) -> Self:
        """Create a new empty log file at *path* (LOG-10).

        Args:
            path: Destination file path.
            poll: Interval in seconds between cross-process polls in ``wait()``.

        Raises:
            FileExistsError: If a file already exists at *path*.
        """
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
        """Open an existing log file at *path* (LOG-10).

        Args:
            path: Path to an existing log file.
            poll: Interval in seconds between cross-process polls in ``wait()``.

        Raises:
            FileNotFoundError: If no file exists at *path*.
            NotALog: If the file is not a valid Tinderbox log of format ``FORM``.
        """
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
        """Open an autocommit SQLite connection to *where* without reading it yet.

        Uses ``isolation_level=None`` so statements run outside implicit
        transactions unless this class opens one explicitly.
        """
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
        """Wait up to *timeout* seconds for an entry at *offset*.

        Appends on this instance wake waiting threads immediately; appends from
        other processes are detected on the next poll (spaced by ``poll`` seconds).
        """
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
        """Close the SQLite connection; the log cannot be used afterwards."""
        with self._changed:
            self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.close()
