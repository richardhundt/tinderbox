"""The step's test: the returns desk runs in a process, the process is
killed in the middle, and a new process ends the run from the log alone."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tinderbox.log import SqliteLog

ROOT = Path(__file__).resolve().parents[2]
DESK = ROOT / "examples" / "returns-desk" / "desk.py"
LIMIT = 60.0
"""Seconds that one process of this test may take."""

# Return 1 is approved and refunded: six messages.  Return 2 is of a worn item: two.
EVERY = {("R-1", name) for name in ("RequestReturn", "Approve", "Ship", "Received", "Refund", "Refunded")} | {
    ("R-2", "RequestReturn"), ("R-2", "Reject"),
}


def desk(log: Path, *more: str) -> list[str]:
    return [sys.executable, str(DESK), str(log), "--returns", "2", *more]


def environment() -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(ROOT / "src")}


def entries(log: Path) -> list[dict]:
    with SqliteLog.open(log) as opened:
        return [kept.value for kept in opened.read(0, 1000)]


def test_a_new_process_ends_from_the_log_what_a_killed_process_began(tmp_path: Path) -> None:
    log = tmp_path / "desk.sqlite"
    first = subprocess.Popen(desk(log, "--pause", "0.3"), stdout=subprocess.PIPE, text=True, env=environment())
    try:
        assert first.stdout is not None
        seen = [first.stdout.readline().strip() for _ in range(5)]
    finally:
        # Killed while it waits after its fourth message: it closes nothing and says nothing.
        # Support has answered both returns, and the customer of R-1 has not been asked to ship.
        first.kill()
        first.wait(LIMIT)
    assert seen == ["started at offset 0", "R-1 RequestReturn", "R-2 RequestReturn", "R-1 Approve", "R-2 Reject"]
    before = entries(log)
    assert len(before) == 9
    assert {(e["message"]["keys"]["returnId"], e["message"]["message"]) for e in before if e["form"] == "host.entry/1"} != EVERY

    second = subprocess.run(desk(log), capture_output=True, text=True, timeout=LIMIT, env=environment())
    assert second.returncode == 0, second.stderr
    lines = second.stdout.splitlines()
    assert lines[0] == "started at offset 9"
    # It begins no return again, and it sends each message that was left, once.
    assert lines[1:-2] == ["R-1 Ship", "R-1 Received", "R-1 Refund", "R-1 Refunded"]
    assert lines[-2:] == ["done R-1 true", "done R-2 true"]

    after = entries(log)
    assert after[:9] == before
    sent = [(e["message"]["keys"]["returnId"], e["message"]["message"]) for e in after if e["kind"] == "sent"]
    received = [(e["message"]["keys"]["returnId"], e["message"]["message"]) for e in after if e["kind"] == "received"]
    assert len(sent) == len(set(sent)) == 8 and set(sent) == EVERY
    assert sorted(received) == sorted(sent)

    # A third process finds nothing to do.
    third = subprocess.run(desk(log), capture_output=True, text=True, timeout=LIMIT, env=environment())
    assert (third.returncode, third.stdout.splitlines()) == (0, ["started at offset 17", "done R-1 true", "done R-2 true"])
    assert entries(log) == after
