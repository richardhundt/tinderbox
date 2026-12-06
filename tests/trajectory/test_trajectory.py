"""The store of trajectories (``docs/trajectory.md``, TRAJ-1 to TRAJ-6).
The component runs alone: a file in, and what it kept out."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tinderbox.trajectory import CUT, InvalidTrajectoryStoreError, SqliteTrajectories, TurnName

SUPPORT = TurnName("sha256:refund", "support", {"returnId": "R-1"})
OTHER = TurnName("sha256:refund", "support", {"returnId": "R-2"})
CALL = {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "order"}
TEXT = {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m1", "delta": "Unworn."}
SENT = {"cause": 1, "attempt": 1, "offset": 2, "message": "Approve"}
FAILED = {"cause": 1, "attempt": 1, "error": "ModelTimeoutError", "why": "The request timed out.", "retry_after": 1.0}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqliteTrajectories]:
    with SqliteTrajectories.create(tmp_path / "trajectories.sqlite") as made:
        yield made


def kinds(events: list[Any]) -> list[str]:
    return [kept.event["type"] for kept in events]


def test_traj_1_the_first_event_of_a_turn_opens_a_run_and_each_event_has_its_place(store: SqliteTrajectories) -> None:
    assert store.end() == 1 and store.read(0, 10) == []
    first = store.add(SUPPORT, CALL, at=10.0)
    second = store.add(SUPPORT, TEXT, at=11.0)
    # The run begins with RUN_STARTED, which the store makes: the turn is the thread, and the run has a number.
    started, call, text = store.read(0, 10)
    assert started.event == {"type": "RUN_STARTED", "threadId": 'sha256:refund/support/{"returnId":"R-1"}', "runId": "1"}
    assert (started.place, call.place, text.place) == (1, 2, 3) and (first.place, second.place) == (2, 3)
    assert call.event == CALL and text.event == TEXT and (call.run, call.at, call.turn) == (1, 10.0, SUPPORT)
    assert store.end() == 4
    # A read is from a place on, and of so many at most.
    assert [kept.place for kept in store.read(2, 1)] == [2] and store.read(4, 10) == []
    with pytest.raises(ValueError, match="a read is from a place"):
        store.read(-1, 10)


def test_traj_2_what_came_of_the_ask_ends_the_run(store: SqliteTrajectories) -> None:
    store.add(SUPPORT, CALL, at=10.0)
    ended = store.finish(SUPPORT, SENT, at=12.0)
    assert ended is not None and ended.event == {"type": "RUN_FINISHED", "threadId": SUPPORT.thread, "runId": "1", "result": SENT}
    (run,) = store.runs(SUPPORT)
    assert (run.began, run.ended, run.outcome) == (10.0, 12.0, SENT) and kinds(run.events) == ["RUN_STARTED", "TOOL_CALL_START", "RUN_FINISHED"]
    # An ask that failed: the name of the error is the code, what it said is the message, and the rest goes with it.
    store.add(OTHER, CALL, at=20.0)
    failed = store.finish(OTHER, FAILED, at=21.0)
    assert failed is not None and failed.event == {"type": "RUN_ERROR", "message": "The request timed out.", "code": "ModelTimeoutError", "metadata": {"cause": 1, "attempt": 1, "retry_after": 1.0}}
    assert store.runs(OTHER)[0].outcome == FAILED
    # A turn with no open run has nothing to end, and nothing is kept: a function at a role told of nothing.
    end = store.end()
    assert store.finish(SUPPORT, SENT) is None and store.finish(TurnName("sha256:refund", "carrier", {"returnId": "R-1"}), SENT) is None
    assert store.end() == end and len(store.runs(SUPPORT)) == 1


def test_traj_3_a_turn_has_its_runs_in_order_and_no_other_turns_events(store: SqliteTrajectories) -> None:
    store.add(SUPPORT, CALL, at=10.0)
    store.add(OTHER, TEXT, at=10.5)
    store.finish(SUPPORT, FAILED, at=11.0)
    # The turn is asked again: a second run of the same turn.
    store.add(SUPPORT, TEXT, at=12.0)
    store.finish(SUPPORT, {**SENT, "attempt": 2}, at=13.0)
    first, second = store.runs(SUPPORT)
    assert (first.run, second.run) == (1, 3) and first.outcome == FAILED and second.outcome == {**SENT, "attempt": 2}
    assert kinds(first.events) == ["RUN_STARTED", "TOOL_CALL_START", "RUN_ERROR"] and kinds(second.events) == ["RUN_STARTED", "TEXT_MESSAGE_CONTENT", "RUN_FINISHED"]
    assert all(kept.turn == SUPPORT for run in (first, second) for kept in run.events)
    # The other turn has one run, which is open.
    (open_run,) = store.runs(OTHER)
    assert open_run.ended is None and open_run.outcome is None and kinds(open_run.events) == ["RUN_STARTED", "TEXT_MESSAGE_CONTENT"]
    # A read of every turn has them in the order in which they were kept; a read of one turn has only its own.
    assert [kept.run for kept in store.read(0, 100)] == [1, 1, 2, 2, 1, 3, 3, 3]
    assert [kept.run for kept in store.read(0, 100, OTHER)] == [2, 2] and [kept.place for kept in store.read(6, 100, SUPPORT)] == [6, 7, 8]
    # The keys name the turn whatever their order; a turn that was never asked has no run.
    two = TurnName("p", "r", {"a": 1, "b": 2})
    store.add(two, CALL)
    assert len(store.runs(TurnName("p", "r", {"b": 2, "a": 1}))) == 1 and two == TurnName("p", "r", {"b": 2, "a": 1})
    assert store.runs(TurnName("p", "r", {"a": 1})) == []


def test_traj_4_a_run_that_nobody_ended_is_ended_as_cut_off(tmp_path: Path) -> None:
    path = tmp_path / "trajectories.sqlite"
    with SqliteTrajectories.create(path) as store:
        store.add(SUPPORT, CALL, at=10.0)
        store.add(OTHER, CALL, at=10.0)
        store.finish(OTHER, SENT, at=11.0)
    # The process ended while support worked.  The next one ends what was left open.
    with SqliteTrajectories.open(path) as store:
        assert store.cut(at=50.0) == 1 and store.cut(at=51.0) == 0
        (run,) = store.runs(SUPPORT)
        assert run.ended == 50.0 and run.outcome == {"error": CUT, "why": "the deployment stopped while the agent worked"}
        assert run.events[-1].event == {"type": "RUN_ERROR", "message": "the deployment stopped while the agent worked", "code": "Cut"}
        assert store.runs(OTHER)[0].ended == 11.0
        # The turn is asked again: a new run, and not more events of the one that was cut.
        store.add(SUPPORT, TEXT, at=60.0)
        assert [one.run for one in store.runs(SUPPORT)] == [1, 3]


def test_traj_5_a_prune_removes_whole_runs_that_ended_before_a_time(store: SqliteTrajectories) -> None:
    store.add(SUPPORT, CALL, at=10.0)
    store.finish(SUPPORT, SENT, at=11.0)
    store.add(SUPPORT, TEXT, at=20.0)
    store.finish(SUPPORT, SENT, at=21.0)
    store.add(OTHER, CALL, at=5.0)  # open, and older than both
    end = store.end()
    assert store.prune(21.0) == 1
    # The run that ended at 11 is gone, whole; the one that ended at 21 and the open one stay.
    assert [one.run for one in store.runs(SUPPORT)] == [2] and len(store.runs(OTHER)) == 1
    assert [kept.run for kept in store.read(0, 100)] == [2, 2, 2, 3, 3]
    # A place and the number of a run are not given a second time, and a reader passes over what was pruned.
    assert store.end() == end
    again = store.add(TurnName("sha256:refund", "support", {"returnId": "R-3"}), CALL, at=30.0)
    assert again.run == 4 and again.place == end + 1
    assert store.prune(1000.0) == 1 and [one.run for one in store.runs(OTHER)] == [3] and store.prune(1000.0) == 0
    # Also when the last event that was kept is pruned: the end is the place after the last that was ever kept.
    last = store.finish(TurnName("sha256:refund", "support", {"returnId": "R-3"}), SENT, at=31.0)
    assert last is not None and store.prune(1000.0) == 1 and store.end() == last.place + 1 and store.read(last.place, 10) == []


def test_traj_6_the_file_is_made_or_opened_and_another_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "trajectories.sqlite"
    with SqliteTrajectories.create(path) as store:
        store.add(SUPPORT, CALL)
    with pytest.raises(FileExistsError):
        SqliteTrajectories.create(path)
    with SqliteTrajectories.open(path) as store:
        assert len(store.runs(SUPPORT)) == 1
    with pytest.raises(FileNotFoundError, match="no trajectories at"):
        SqliteTrajectories.open(tmp_path / "none.sqlite")
    other = tmp_path / "other.sqlite"
    sqlite3.connect(other).execute("CREATE TABLE t (a)").connection.close()
    with pytest.raises(InvalidTrajectoryStoreError, match="is not trajectories of form 1"):
        SqliteTrajectories.open(other)
    (tmp_path / "text.sqlite").write_text("not a database at all, only some text that is long enough to be read as a header")
    with pytest.raises(InvalidTrajectoryStoreError):
        SqliteTrajectories.open(tmp_path / "text.sqlite")
