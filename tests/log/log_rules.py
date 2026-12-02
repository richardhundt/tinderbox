"""The rules of ``docs/log.md`` that every log keeps, as tests.

A test class for one kind of log inherits ``LogRules`` and gives two
fixtures: ``log``, a new and empty log, and ``again``, a function that
opens the same log a second time, as another process would.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from tinderbox.log import Entry, Log, follow

VALUES: list[Any] = [
    {"outcome": "accepted", "keys": {"id": "R-1"}, "out": {"p": "from a"}},
    [],
    [1, 2.5, "three", None, True, {"deep": [{"deeper": []}]}],
    "Größe 44",
    "",
    0,
    -1.5e300,
    10**30,
    None,
    False,
    {},
]


class LogRules:
    def test_log_1_an_entry_is_a_json_value_and_is_read_back_equal(self, log: Log) -> None:
        for value in VALUES:
            log.append(value)
        assert [entry.value for entry in log.read(0, 100)] == VALUES
        # Equal as JSON values: `False` is not `0`, and `None` is there.
        assert [type(entry.value) for entry in log.read(0, 100)] == [type(value) for value in VALUES]

    @pytest.mark.parametrize(
        "value",
        [
            (1, 2),
            {"a": (1, 2)},
            {1: "a"},
            {None: "a"},
            float("nan"),
            [float("inf")],
            {"a": object()},
            {"a": {1, 2}},
            b"bytes",
            "\ud800",
        ],
        ids=["tuple", "tuple inside", "number as a name", "null as a name", "nan", "infinity", "object", "set", "bytes", "half a pair"],
    )
    def test_log_1_a_value_that_is_not_json_is_refused_and_nothing_is_written(self, log: Log, value: Any) -> None:
        with pytest.raises(ValueError, match="an entry is a JSON value"):
            log.append(value)
        assert log.end() == 0
        assert log.read(0, 10) == []

    def test_log_2_offsets_start_at_0_and_have_no_gap(self, log: Log) -> None:
        assert [log.append({"n": n}) for n in range(25)] == list(range(25))
        # A refused value takes no offset.
        with pytest.raises(ValueError):
            log.append((1,))
        assert log.append("next") == 25

    def test_log_3_an_entry_is_there_for_every_reader_when_append_returns(
        self, log: Log, again: Callable[[], Log]
    ) -> None:
        other = again()
        assert log.append("first") == 0
        assert other.read(0, 10) == [Entry(0, "first")]
        assert other.append("second") == 1
        assert log.read(0, 10) == [Entry(0, "first"), Entry(1, "second")]
        assert again().read(1, 10) == [Entry(1, "second")]

    def test_log_5_read_gives_the_entries_from_an_offset_in_order(self, log: Log) -> None:
        for n in range(10):
            log.append(n)
        assert log.read(0, 3) == [Entry(0, 0), Entry(1, 1), Entry(2, 2)]
        assert log.read(7, 100) == [Entry(7, 7), Entry(8, 8), Entry(9, 9)]
        assert log.read(10, 5) == []
        assert log.read(999, 5) == []

    @pytest.mark.parametrize(("start", "limit"), [(-1, 1), (0, 0), (0, -3), (True, 1), (0, True), ("0", 1), (0.0, 1), (0, 1.0)])
    def test_log_5_read_refuses_an_offset_or_a_limit_that_is_not_a_whole_number(
        self, log: Log, start: Any, limit: Any
    ) -> None:
        with pytest.raises(ValueError, match="a whole number"):
            log.read(start, limit)

    def test_log_6_end_is_the_count_of_the_entries(self, log: Log, again: Callable[[], Log]) -> None:
        assert log.end() == 0
        log.append("a")
        log.append("b")
        assert log.end() == 2
        assert again().end() == 2

    def test_log_7_wait_is_true_at_once_when_the_entry_is_there(self, log: Log) -> None:
        log.append("a")
        began = time.monotonic()
        assert log.wait(0, 5.0) is True
        assert time.monotonic() - began < 1.0

    def test_log_7_wait_is_false_after_the_timeout(self, log: Log) -> None:
        began = time.monotonic()
        assert log.wait(0, 0.2) is False
        assert 0.2 <= time.monotonic() - began < 2.0

    def test_log_7_wait_wakes_for_an_entry_that_another_handle_adds(self, log: Log, again: Callable[[], Log]) -> None:
        other = again()
        timer = threading.Timer(0.2, other.append, args=("late",))
        timer.start()
        try:
            assert log.wait(0, 5.0) is True
        finally:
            timer.join(5.0)
        assert log.read(0, 1) == [Entry(0, "late")]

    def test_log_8_follow_gives_each_entry_once_with_what_is_added_later(
        self, log: Log, again: Callable[[], Log]
    ) -> None:
        for n in range(5):
            log.append(n)
        other = again()

        def later() -> None:
            for n in range(5, 12):
                other.append(n)
                time.sleep(0.01)

        writer = threading.Thread(target=later)
        writer.start()
        try:
            # A batch of 2: `follow` reads several times, and loses none.
            seen = list(follow(log, 0, timeout=1.0, batch=2))
        finally:
            writer.join(5.0)
        assert seen == [Entry(n, n) for n in range(12)]

    def test_log_8_follow_starts_at_the_offset_it_is_given(self, log: Log) -> None:
        for n in range(6):
            log.append(n)
        assert list(follow(log, 4, timeout=0.1)) == [Entry(4, 4), Entry(5, 5)]
        assert list(follow(log, 6, timeout=0.1)) == []

    def test_log_9_appends_at_the_same_time_each_get_an_offset_of_their_own(
        self, log: Log, again: Callable[[], Log]
    ) -> None:
        handles = [log, log, again(), again()]
        offsets: list[list[int]] = [[] for _ in handles]

        def write(index: int) -> None:
            for n in range(40):
                offsets[index].append(handles[index].append({"writer": index, "n": n}))

        writers = [threading.Thread(target=write, args=(index,)) for index in range(len(handles))]
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join(30.0)
        assert sorted(offset for mine in offsets for offset in mine) == list(range(160))
        for mine in offsets:
            assert mine == sorted(mine)
        # Each entry is at the offset that its append returned.
        entries = log.read(0, 1000)
        assert [entry.offset for entry in entries] == list(range(160))
        for index, mine in enumerate(offsets):
            assert [entries[offset].value for offset in mine] == [{"writer": index, "n": n} for n in range(40)]
