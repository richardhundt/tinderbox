"""The log from a shell, each call a process of its own."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tinderbox.log import Entry, SqliteLog

SOURCE = Path(__file__).resolve().parents[2] / "src"
LIMIT = 30.0
"""Seconds that one process of a test may take."""


def command(*arguments: str) -> list[str]:
    return [sys.executable, "-m", "tinderbox.log", *arguments]


def environment() -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(SOURCE)}


def run(*arguments: str, lines: list[object] | None = None) -> subprocess.CompletedProcess[str]:
    text = None if lines is None else "".join(json.dumps(line) + "\n" for line in lines)
    return subprocess.run(command(*arguments), input=text, capture_output=True, text=True, timeout=LIMIT, env=environment())


def test_create_append_end_and_read(tmp_path: Path) -> None:
    path = str(tmp_path / "log.sqlite")
    assert run("create", path).returncode == 0

    appended = run("append", path, lines=[{"a": 1}, "Größe", [1, 2]])
    assert (appended.returncode, appended.stdout) == (0, "0\n1\n2\n")
    assert run("end", path).stdout == "3\n"

    read = run("read", path)
    assert [json.loads(line) for line in read.stdout.splitlines()] == [
        {"offset": 0, "entry": {"a": 1}},
        {"offset": 1, "entry": "Größe"},
        {"offset": 2, "entry": [1, 2]},
    ]
    assert "Größe" in read.stdout
    assert run("read", path, "--from", "1", "--limit", "1").stdout == '{"offset":1,"entry":"Größe"}\n'
    assert run("read", path, "--from", "3").stdout == ""


def test_read_gives_every_entry_when_there_are_more_than_one_batch(tmp_path: Path) -> None:
    path = str(tmp_path / "log.sqlite")
    run("create", path)
    assert run("append", path, lines=list(range(250))).returncode == 0
    read = run("read", path, "--from", "20")
    assert [json.loads(line)["entry"] for line in read.stdout.splitlines()] == list(range(20, 250))


def test_each_refusal_is_one_line_and_a_status_of_1(tmp_path: Path) -> None:
    path = str(tmp_path / "log.sqlite")
    absent = run("read", path)
    assert (absent.returncode, absent.stdout) == (1, "")
    assert absent.stderr.startswith("FileNotFoundError: no log at ")

    run("create", path)
    twice = run("create", path)
    assert twice.returncode == 1 and twice.stderr.startswith("FileExistsError")

    (tmp_path / "notes.txt").write_text("not a log")
    other = run("end", str(tmp_path / "notes.txt"))
    assert other.returncode == 1 and other.stderr.startswith("InvalidLogError")

    before = run("read", path, "--from", "-1")
    assert before.returncode == 1 and "a whole number of 0 or more" in before.stderr


def test_append_stops_at_a_line_that_is_not_json_and_keeps_the_lines_before(tmp_path: Path) -> None:
    path = str(tmp_path / "log.sqlite")
    run("create", path)
    broken = subprocess.run(
        command("append", path), input='{"a": 1}\n\n{broken\n{"c": 3}\n', capture_output=True, text=True, timeout=LIMIT, env=environment()
    )
    assert (broken.returncode, broken.stdout) == (1, "0\n")
    assert broken.stderr.startswith("ValueError: line 3 is not JSON")
    assert run("end", path).stdout == "1\n"

    not_a_number = run("append", path, lines=[float("nan")])
    assert not_a_number.returncode == 1 and "an entry is a JSON value" in not_a_number.stderr
    assert run("end", path).stdout == "1\n"


def test_log_3_an_entry_is_kept_when_its_process_is_killed(tmp_path: Path) -> None:
    path = tmp_path / "log.sqlite"
    run("create", str(path))
    writer = subprocess.Popen(
        command("append", str(path)), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=environment()
    )
    try:
        assert writer.stdin is not None and writer.stdout is not None
        writer.stdin.write('{"kept": 1}\n')
        writer.stdin.flush()
        # The offset is printed when `append` has returned.  The process is
        # then killed with its input still open: it closes nothing.
        assert writer.stdout.readline() == "0\n"
    finally:
        writer.kill()
        writer.wait(LIMIT)
    with SqliteLog.open(path) as log:
        assert log.read(0, 10) == [Entry(0, {"kept": 1})]
        assert log.append("after") == 1


def test_log_8_follow_prints_what_another_process_adds_later(tmp_path: Path) -> None:
    path = str(tmp_path / "log.sqlite")
    run("create", path)
    run("append", path, lines=["before"])
    follower = subprocess.Popen(
        command("follow", path, "--from", "0", "--timeout", "3"), stdout=subprocess.PIPE, text=True, env=environment()
    )
    try:
        assert follower.stdout is not None
        assert json.loads(follower.stdout.readline()) == {"offset": 0, "entry": "before"}
        assert run("append", path, lines=["later", "last"]).stdout == "1\n2\n"
        assert json.loads(follower.stdout.readline()) == {"offset": 1, "entry": "later"}
        assert json.loads(follower.stdout.readline()) == {"offset": 2, "entry": "last"}
        # No entry for three seconds: the follower ends by itself.
        assert follower.wait(LIMIT) == 0
        assert follower.stdout.read() == ""
    finally:
        if follower.poll() is None:
            follower.kill()
            follower.wait(LIMIT)


def test_log_9_three_processes_append_at_the_same_time(tmp_path: Path) -> None:
    path = str(tmp_path / "log.sqlite")
    run("create", path)
    writers = [
        subprocess.Popen(command("append", path), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=environment())
        for _ in range(3)
    ]
    printed: list[list[int]] = []
    try:
        for index, writer in enumerate(writers):
            assert writer.stdin is not None
            writer.stdin.write("".join(json.dumps({"writer": index, "n": n}) + "\n" for n in range(40)))
            writer.stdin.close()
        for writer in writers:
            assert writer.stdout is not None
            printed.append([int(line) for line in writer.stdout.read().splitlines()])
            assert writer.wait(LIMIT) == 0
    finally:
        for writer in writers:
            if writer.poll() is None:
                writer.kill()
                writer.wait(LIMIT)
    assert sorted(offset for mine in printed for offset in mine) == list(range(120))
    with SqliteLog.open(path) as log:
        entries = log.read(0, 1000)
    for index, mine in enumerate(printed):
        assert [entries[offset].value for offset in mine] == [{"writer": index, "n": n} for n in range(40)]
