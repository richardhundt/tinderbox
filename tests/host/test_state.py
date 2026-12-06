"""The state stores (``docs/host.md``, STATE-1 to STATE-6): the rules of
every store for each of the two, and what is the SQLite store's own."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from state_rules import P, StateRules, mark, row

from tinderbox.host import InvalidStateFileError, MemoryState, Row, SqliteState, StateStore


class TestMemoryState(StateRules):
    @pytest.fixture
    def state(self) -> MemoryState:
        return MemoryState()

    @pytest.fixture
    def again(self, state: MemoryState) -> Callable[[], StateStore]:
        # The rows are in the process: a host that starts again in the same process finds the same store.
        return lambda: state

    def test_state_5_the_rows_are_the_stores_own(self, state: MemoryState) -> None:
        given = row("a", "one", x=1)
        state.write([given], mark(1))
        # What a caller does to the record of a row that it was given back is the caller's affair; the row itself is another object.
        assert state.get(P, "a", b"one") is not given
        with MemoryState() as other:
            assert other.mark() is None and other.get(P, "a", b"one") is None


class TestSqliteState(StateRules):
    @pytest.fixture
    def handles(self) -> Iterator[list[SqliteState]]:
        opened: list[SqliteState] = []
        yield opened
        for state in opened:
            state.close()

    @pytest.fixture
    def state(self, tmp_path: Path, handles: list[SqliteState]) -> SqliteState:
        handles.append(SqliteState.create(tmp_path / "desk.state"))
        return handles[-1]

    @pytest.fixture
    def again(self, tmp_path: Path, handles: list[SqliteState]) -> Callable[[], StateStore]:
        def open_it() -> SqliteState:
            # Another handle on the same file, as a process that starts later has.
            handles.append(SqliteState.open(tmp_path / "desk.state"))
            return handles[-1]

        return open_it

    def test_state_5_a_write_that_fails_leaves_the_rows_and_the_mark_as_they_were(self, state: SqliteState) -> None:
        state.write([row("a", "one", x=1)], mark(1))
        not_json: Any = {"cells": {1, 2}}
        with pytest.raises(TypeError):
            state.write([row("a", "two"), Row(P, "a", b"three", not_json, True)], mark(9))
        assert state.mark() == mark(1) and [one.enactment for one in state.rows(P, "a")] == [b"one"]
        # And one that the database refuses in the middle: no row of it is there, and the mark is the one before.
        with pytest.raises(sqlite3.Error):
            state.write([row("a", "four"), Row(P, None, b"five", {"seed": {}, "entry": {}, "cells": {}}, True)], mark(9))  # type: ignore[arg-type]  # a row with no role
        assert state.mark() == mark(1) and [one.enactment for one in state.rows(P, "a")] == [b"one"]

    def test_state_6_the_file_is_made_once_and_only_a_state_is_opened(self, tmp_path: Path) -> None:
        path = tmp_path / "desk.state"
        with SqliteState.create(path) as state:
            assert state.path == path
            state.write([row("a", "one")], mark(1))
        with pytest.raises(FileExistsError):
            SqliteState.create(path)
        with pytest.raises(FileNotFoundError):
            SqliteState.open(tmp_path / "nowhere.state")
        (tmp_path / "notes.txt").write_text("not a database, and longer than the header of one" * 10)
        with pytest.raises(InvalidStateFileError, match="is not a database"):
            SqliteState.open(tmp_path / "notes.txt")
        # A database that is not a state: here, one with no mark of a state on it.
        sqlite3.connect(tmp_path / "other.sqlite").execute("CREATE TABLE t (x)").connection.close()
        with pytest.raises(InvalidStateFileError, match="is not the state of a host"):
            SqliteState.open(tmp_path / "other.sqlite")
        with SqliteState.open(path) as state:
            assert state.get(P, "a", b"one") == row("a", "one")
        # A store that is closed is of no use.
        with pytest.raises(sqlite3.ProgrammingError):
            state.mark()
