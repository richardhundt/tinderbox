"""The log in a SQLite file: the rules of every log, and what is its own."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from log_rules import LogRules

from tinderbox.log import Entry, InvalidLogError, SqliteLog


class TestSqliteLog(LogRules):
    @pytest.fixture
    def handles(self) -> Iterator[list[SqliteLog]]:
        opened: list[SqliteLog] = []
        yield opened
        for log in opened:
            log.close()

    @pytest.fixture
    def log(self, tmp_path: Path, handles: list[SqliteLog]) -> SqliteLog:
        handles.append(SqliteLog.create(tmp_path / "log.sqlite"))
        return handles[-1]

    @pytest.fixture
    def again(self, tmp_path: Path, handles: list[SqliteLog]) -> Callable[[], SqliteLog]:
        def open_it() -> SqliteLog:
            handles.append(SqliteLog.open(tmp_path / "log.sqlite"))
            return handles[-1]

        return open_it


def test_log_3_an_entry_is_there_after_the_log_is_closed_and_opened(tmp_path: Path) -> None:
    with SqliteLog.create(tmp_path / "log.sqlite") as log:
        log.append({"kept": True})
    with SqliteLog.open(tmp_path / "log.sqlite") as log:
        assert log.read(0, 10) == [Entry(0, {"kept": True})]
        assert log.append("next") == 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE entry SET value = '\"changed\"' WHERE offset = 0",
        "UPDATE entry SET offset = 7 WHERE offset = 0",
        "DELETE FROM entry WHERE offset = 0",
        "DELETE FROM entry",
    ],
)
def test_log_4_the_file_refuses_a_change_or_a_removal_of_an_entry(tmp_path: Path, statement: str) -> None:
    with SqliteLog.create(tmp_path / "log.sqlite") as log:
        log.append("first")
        log.append("second")
    # Not through the log, which has no such function: straight at the file.
    connection = sqlite3.connect(tmp_path / "log.sqlite")
    try:
        with pytest.raises(sqlite3.IntegrityError, match="an entry of a log"):
            connection.execute(statement)
    finally:
        connection.close()
    with SqliteLog.open(tmp_path / "log.sqlite") as log:
        assert log.read(0, 10) == [Entry(0, "first"), Entry(1, "second")]


def test_log_10_create_refuses_a_file_that_is_there(tmp_path: Path) -> None:
    SqliteLog.create(tmp_path / "log.sqlite").close()
    with pytest.raises(FileExistsError):
        SqliteLog.create(tmp_path / "log.sqlite")
    (tmp_path / "notes.txt").write_text("not a log")
    with pytest.raises(FileExistsError):
        SqliteLog.create(tmp_path / "notes.txt")
    assert (tmp_path / "notes.txt").read_text() == "not a log"


def test_log_10_open_refuses_a_path_with_no_file_and_makes_none(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        SqliteLog.open(tmp_path / "absent.sqlite")
    assert list(tmp_path.iterdir()) == []


def test_log_10_open_refuses_a_file_that_is_not_a_log(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("not a database at all, " * 10)
    with pytest.raises(InvalidLogError):
        SqliteLog.open(tmp_path / "notes.txt")

    connection = sqlite3.connect(tmp_path / "other.sqlite")
    connection.execute("CREATE TABLE entry (offset INTEGER PRIMARY KEY, value TEXT NOT NULL)")
    connection.commit()
    connection.close()
    with pytest.raises(InvalidLogError):
        SqliteLog.open(tmp_path / "other.sqlite")

    (tmp_path / "empty.sqlite").write_bytes(b"")
    with pytest.raises(InvalidLogError):
        SqliteLog.open(tmp_path / "empty.sqlite")


def test_log_10_open_refuses_a_log_of_another_form(tmp_path: Path) -> None:
    SqliteLog.create(tmp_path / "log.sqlite").close()
    connection = sqlite3.connect(tmp_path / "log.sqlite")
    connection.execute("PRAGMA user_version = 2")
    connection.close()
    with pytest.raises(InvalidLogError, match="form 1"):
        SqliteLog.open(tmp_path / "log.sqlite")
