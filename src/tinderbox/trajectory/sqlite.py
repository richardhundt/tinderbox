"""SQLite implementation of the `Trajectories` storage port."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from ag_ui.core import BaseEvent, RunErrorEvent, RunFinishedEvent, RunStartedEvent

from tinderbox.trajectory.port import CUT, Run, StoredEvent, TurnName

APPLICATION_ID = 0x54524A59
"""SQLite `application_id` magic number identifying trajectory files (`"TRJY"`)."""

FORM = 1
"""Schema format version stored in SQLite `user_version`."""

_SCHEMA = (
    # AUTOINCREMENT guarantees sequence numbers and run IDs are never reused after pruning.
    "CREATE TABLE run (run INTEGER PRIMARY KEY AUTOINCREMENT, protocol TEXT NOT NULL, role TEXT NOT NULL, enactment TEXT NOT NULL, "
    "began REAL NOT NULL, ended REAL, outcome TEXT) STRICT",
    "CREATE INDEX run_of_turn ON run (protocol, role, enactment, run)",
    "CREATE UNIQUE INDEX open_run ON run (protocol, role, enactment) WHERE ended IS NULL",
    "CREATE INDEX run_by_end ON run (ended) WHERE ended IS NOT NULL",
    "CREATE TABLE event (place INTEGER PRIMARY KEY AUTOINCREMENT, run INTEGER NOT NULL REFERENCES run (run), at REAL NOT NULL, value TEXT NOT NULL) STRICT",
    "CREATE INDEX event_of_run ON event (run, place)",
    f"PRAGMA application_id = {APPLICATION_ID}",
    f"PRAGMA user_version = {FORM}",
)

_EVENTS = "SELECT event.place, event.run, event.at, run.protocol, run.role, run.enactment, event.value FROM event JOIN run ON run.run = event.run"


class InvalidTrajectoryStoreError(Exception):
    """Raised when a file is not a valid trajectory store or has an unsupported format version."""


def _json(event: BaseEvent) -> dict[str, Any]:
    return event.model_dump(mode="json", by_alias=True, exclude_none=True)


class SqliteTrajectories:
    """SQLite-backed `Trajectories` store persisted in a single file.

    Use `create()` to initialize a new file and `open()` for an existing one.
    Assumes a single writer process.
    """

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._connection = connection
        self._lock = threading.Lock()
        self.path = path

    @classmethod
    def create(cls, path: str | os.PathLike[str]) -> Self:
        """Create a new, empty trajectory store at `path`.

        Raises:
            FileExistsError: If a file already exists at `path`.
        """
        where = Path(path)
        with open(where, "x"):
            pass
        connection = sqlite3.connect(f"{where.resolve().as_uri()}?mode=rw", uri=True, timeout=30.0, isolation_level=None, check_same_thread=False)
        connection.execute("PRAGMA journal_mode = WAL")
        cls._configure_connection(connection)
        connection.execute("BEGIN")
        for statement in _SCHEMA:
            connection.execute(statement)
        connection.execute("COMMIT")
        return cls(connection, where)

    @classmethod
    def open(cls, path: str | os.PathLike[str]) -> Self:
        """Open an existing trajectory store at `path`.

        Raises:
            FileNotFoundError: If no file exists at `path`.
            InvalidTrajectoryStoreError: If the file is not a valid trajectory store or has
                an unsupported format version.
        """
        where = Path(path)
        if not where.is_file():
            raise FileNotFoundError(f"no trajectories at {where}")
        connection = sqlite3.connect(f"{where.resolve().as_uri()}?mode=rw", uri=True, timeout=30.0, isolation_level=None, check_same_thread=False)
        try:
            (application,) = connection.execute("PRAGMA application_id").fetchone()
            (form,) = connection.execute("PRAGMA user_version").fetchone()
            cls._configure_connection(connection)
        except sqlite3.DatabaseError as error:
            connection.close()
            raise InvalidTrajectoryStoreError(f"{where} is not trajectories: {error}") from error
        if application != APPLICATION_ID or form != FORM:
            connection.close()
            raise InvalidTrajectoryStoreError(f"{where} is not trajectories of form {FORM}")
        return cls(connection, where)

    @staticmethod
    def _configure_connection(connection: sqlite3.Connection) -> None:
        # NORMAL skips per-commit fsync; a crash can only lose telemetry, never protocol state.
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("PRAGMA foreign_keys = ON")

    # -- writing -----------------------------------------------------------------------

    def add(self, turn: TurnName, event: Mapping[str, Any], *, at: float | None = None) -> StoredEvent:
        now = time.time() if at is None else at
        with self._lock, self._transaction() as connection:
            run = self._find_open_run(connection, turn)
            if run is None:
                run = connection.execute("INSERT INTO run (protocol, role, enactment, began) VALUES (?, ?, ?, ?)", (turn.protocol, turn.role, turn.enactment, now)).lastrowid
                assert run is not None
                self._insert_event(connection, run, now, _json(RunStartedEvent(thread_id=turn.thread, run_id=str(run))))
            return StoredEvent(self._insert_event(connection, run, now, dict(event)), run, now, turn, dict(event))

    def finish(self, turn: TurnName, outcome: Mapping[str, Any], *, at: float | None = None) -> StoredEvent | None:
        now = time.time() if at is None else at
        with self._lock, self._transaction() as connection:
            run = self._find_open_run(connection, turn)
            if run is None:
                return None
            return self._finish_run(connection, run, turn, dict(outcome), now)

    def cut(self, *, at: float | None = None) -> int:
        now = time.time() if at is None else at
        with self._lock, self._transaction() as connection:
            left = connection.execute("SELECT run, protocol, role, enactment FROM run WHERE ended IS NULL ORDER BY run").fetchall()
            for run, protocol, role, enactment in left:
                self._finish_run(connection, run, TurnName(protocol, role, json.loads(enactment)), {"error": CUT, "why": "the deployment stopped while the agent worked"}, now)
        return len(left)

    def prune(self, before: float) -> int:
        with self._lock, self._transaction() as connection:
            connection.execute("DELETE FROM event WHERE run IN (SELECT run FROM run WHERE ended < ?)", (before,))
            # Open runs have ended = NULL, which never satisfies `ended < ?`, so they are preserved.
            return connection.execute("DELETE FROM run WHERE ended < ?", (before,)).rowcount

    def _find_open_run(self, connection: sqlite3.Connection, turn: TurnName) -> int | None:
        found = connection.execute("SELECT run FROM run WHERE protocol = ? AND role = ? AND enactment = ? AND ended IS NULL", (turn.protocol, turn.role, turn.enactment)).fetchone()
        return None if found is None else found[0]

    def _finish_run(self, connection: sqlite3.Connection, run: int, turn: TurnName, outcome: dict[str, Any], now: float) -> StoredEvent:
        if outcome.get("error") is not None:
            rest = {name: value for name, value in outcome.items() if name not in ("error", "why")}
            event = _json(RunErrorEvent(message=str(outcome.get("why", "")), code=str(outcome["error"]), metadata=rest or None))
        else:
            event = _json(RunFinishedEvent(thread_id=turn.thread, run_id=str(run), result=outcome))
        place = self._insert_event(connection, run, now, event)
        connection.execute("UPDATE run SET ended = ?, outcome = ? WHERE run = ?", (now, json.dumps(outcome, ensure_ascii=False), run))
        return StoredEvent(place, run, now, turn, event)

    def _insert_event(self, connection: sqlite3.Connection, run: int, now: float, event: dict[str, Any]) -> int:
        place = connection.execute("INSERT INTO event (run, at, value) VALUES (?, ?, ?)", (run, now, json.dumps(event, ensure_ascii=False))).lastrowid
        assert place is not None
        return place

    def _transaction(self) -> _Transaction:
        return _Transaction(self._connection)

    # -- reading -----------------------------------------------------------------------

    def runs(self, turn: TurnName) -> list[Run]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT run, began, ended, outcome FROM run WHERE protocol = ? AND role = ? AND enactment = ? ORDER BY run", (turn.protocol, turn.role, turn.enactment)
            ).fetchall()
            events = self._connection.execute(_EVENTS + " WHERE run.protocol = ? AND run.role = ? AND run.enactment = ? ORDER BY event.place", (turn.protocol, turn.role, turn.enactment)).fetchall()
        stored = [self._row_to_event(row) for row in events]
        return [Run(run, turn, began, ended, None if outcome is None else json.loads(outcome), [one for one in stored if one.run == run]) for run, began, ended, outcome in rows]

    def read(self, start: int, limit: int, turn: TurnName | None = None) -> list[StoredEvent]:
        if start < 0 or limit < 1:
            raise ValueError(f"a read is from a place that is 0 or more, of 1 event or more: not from {start}, of {limit}")
        with self._lock:
            if turn is None:
                rows = self._connection.execute(_EVENTS + " WHERE event.place >= ? ORDER BY event.place LIMIT ?", (start, limit)).fetchall()
            else:
                rows = self._connection.execute(
                    _EVENTS + " WHERE event.place >= ? AND run.protocol = ? AND run.role = ? AND run.enactment = ? ORDER BY event.place LIMIT ?",
                    (start, turn.protocol, turn.role, turn.enactment, limit),
                ).fetchall()
        return [self._row_to_event(row) for row in rows]

    def end(self) -> int:
        with self._lock:
            # sqlite_sequence tracks the highest AUTOINCREMENT place ever issued, even after pruning.
            found = self._connection.execute("SELECT seq FROM sqlite_sequence WHERE name = 'event'").fetchone()
        return 1 if found is None else found[0] + 1

    @staticmethod
    def _row_to_event(row: tuple[int, int, float, str, str, str, str]) -> StoredEvent:
        place, run, at, protocol, role, enactment, value = row
        return StoredEvent(place, run, at, TurnName(protocol, role, json.loads(enactment)), json.loads(value))

    # -- lifecycle ---------------------------------------------------------------------

    def close(self) -> None:
        """Close the SQLite connection; the store cannot be used afterward."""
        with self._lock:
            self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()


class _Transaction:
    """Context manager wrapping a SQLite `BEGIN IMMEDIATE` write transaction.

    Commits on normal exit and rolls back if the block raises.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def __enter__(self) -> sqlite3.Connection:
        self._connection.execute("BEGIN IMMEDIATE")
        return self._connection

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self._connection.execute("COMMIT" if kind is None else "ROLLBACK")
