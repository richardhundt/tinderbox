"""Tests for the tickless ``tinderbox.schedule`` surface and ``scheduler`` Firebox plugin."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from firebox import BadEntry, Entry, Kernel, plugins

from tinderbox.log import Log
from tinderbox.runtime import Runtime
from tinderbox.schedule import (
    CronExpression,
    InvalidCronError,
    ScheduledFire,
    Scheduler,
    ScheduleSkipped,
)

ROOT = Path(__file__).resolve().parents[2]
REFUND = ROOT / "examples" / "returns-desk" / "refund.protocol.json"

_CALLBACK_HITS: list[tuple[str, datetime]] = []


async def _record_callback(job: str, at: datetime) -> str:
    _CALLBACK_HITS.append((job, at))
    return f"ran:{job}"


def test_cron_expression_parsing_and_next_after() -> None:
    utc = timezone.utc

    # Every 15 minutes.
    expr = CronExpression.parse("*/15 * * * *")
    assert expr.next_after(datetime(2026, 3, 10, 14, 7, 30, tzinfo=utc)) == datetime(2026, 3, 10, 14, 15, tzinfo=utc)
    assert expr.next_after(datetime(2026, 3, 10, 14, 45, 0, tzinfo=utc)) == datetime(2026, 3, 10, 15, 0, tzinfo=utc)

    # Alias @daily at midnight, preserving IANA timezone.
    zurich = ZoneInfo("Europe/Zurich")
    daily = CronExpression.parse("@daily")
    nxt = daily.next_after(datetime(2026, 6, 1, 0, 0, tzinfo=zurich))
    assert nxt == datetime(2026, 6, 2, 0, 0, tzinfo=zurich)

    # Sunday expressed as 7 matches Sunday (2026-03-15 is a Sunday).
    sun = CronExpression.parse("30 8 * * 7")
    assert sun.next_after(datetime(2026, 3, 14, 12, 0, tzinfo=utc)) == datetime(2026, 3, 15, 8, 30, tzinfo=utc)

    # Standard Vixie cron union when both DOM and DOW are restricted:
    # 2026-03-15 is Sunday (dow=0); 2026-03-16 is Monday; 15th or Wednesday (dow=3, 2026-03-18).
    both = CronExpression.parse("0 9 15 * 3")
    assert both.next_after(datetime(2026, 3, 14, 10, 0, tzinfo=utc)) == datetime(2026, 3, 15, 9, 0, tzinfo=utc)
    assert both.next_after(datetime(2026, 3, 15, 9, 0, tzinfo=utc)) == datetime(2026, 3, 18, 9, 0, tzinfo=utc)

    # Leap day jump (2026 -> 2028-02-29).
    leap = CronExpression.parse("0 0 29 2 *")
    assert leap.next_after(datetime(2026, 3, 1, 0, 0, tzinfo=utc)) == datetime(2028, 2, 29, 0, 0, tzinfo=utc)

    # Invalid expressions fail loudly.
    for bad in ("* * *", "60 * * * *", "*/0 * * * *", "10-5 * * * *", "abc * * * *"):
        with pytest.raises(InvalidCronError):
            CronExpression.parse(bad)


def test_scheduler_config_validation() -> None:
    # Missing both cron and every.
    with pytest.raises(BadEntry):
        plugins([Entry(id="sched", name="scheduler", config={"jobs": [{"name": "j1"}]})])
    # Setting both cron and every.
    with pytest.raises(BadEntry):
        plugins([Entry(id="sched", name="scheduler", config={"jobs": [{"name": "j1", "cron": "@hourly", "every": 60}]})])
    # Duplicate job names.
    with pytest.raises(BadEntry):
        plugins(
            [
                Entry(
                    id="sched",
                    name="scheduler",
                    config={"jobs": [{"name": "dup", "every": 10}, {"name": "dup", "every": 20}]},
                )
            ]
        )
    # Unknown timezone.
    with pytest.raises(BadEntry):
        plugins([Entry(id="sched", name="scheduler", config={"timezone": "Mars/Olympus", "jobs": []})])


@pytest.mark.asyncio
async def test_scheduler_fires_protocol_opening_and_manual_trigger(tmp_path: Path) -> None:
    _CALLBACK_HITS.clear()
    fired: list[ScheduledFire] = []

    entries = [
        Entry(id="log", name="sqlite-log", config={"file": "work.log"}),
        Entry(id="state", name="memory-state"),
        Entry(id="runtime", name="runtime", config={"protocols": [str(REFUND)]}),
        Entry(
            id="sched",
            name="scheduler",
            config={
                "jobs": [
                    {
                        "name": "auto-refund",
                        "every": 0.05,
                        "role": "Refund/customer",
                        "message": "RequestReturn",
                        "out": {"returnId": "R-{{uuid}}", "orderId": "O-1", "item": "boots", "reason": "fit"},
                        "by": "cron-bot",
                    },
                    {
                        "name": "manual-only",
                        "cron": "0 3 * * *",
                        "enabled": False,
                        "function": f"{__name__}:_record_callback",
                    },
                ]
            },
        ),
    ]

    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        kernel.events.on(ScheduledFire, lambda ev: fired.append(ev))
        sched = kernel.get(Scheduler)
        log = kernel.get(Log)

        # Wait briefly for at least one tickless interval firing.
        deadline = asyncio.get_running_loop().time() + 2.0
        while not any(ev.job == "auto-refund" for ev in fired) and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.02)

        assert any(ev.job == "auto-refund" and ev.trigger == "schedule" for ev in fired)
        sent = [e.value["message"] for e in log.read(0, 100) if e.value.get("kind") == "sent"]
        assert any(m["message"] == "RequestReturn" and m["keys"]["returnId"].startswith("R-") for m in sent)

        # Disabled job never fired automatically, but triggers cleanly on demand.
        assert not any(ev.job == "manual-only" for ev in fired)
        res = await sched.trigger("manual-only")
        assert res == "ran:manual-only"
        assert len(_CALLBACK_HITS) == 1 and _CALLBACK_HITS[0][0] == "manual-only"

        statuses = {s.name: s for s in sched.jobs()}
        assert statuses["auto-refund"].run_count >= 1
        assert statuses["manual-only"].run_count == 1
        assert statuses["manual-only"].last_error is None


@pytest.mark.asyncio
async def test_scheduler_when_idle_skips_while_dispatch_is_active(tmp_path: Path) -> None:
    _CALLBACK_HITS.clear()
    started = asyncio.Event()
    release = asyncio.Event()
    skipped: list[ScheduleSkipped] = []
    fired: list[ScheduledFire] = []

    async def slow_support(_turn: Any) -> Any:
        started.set()
        await release.wait()
        return None

    entries = [
        Entry(id="log", name="sqlite-log", config={"file": "work.log"}),
        Entry(id="state", name="memory-state"),
        Entry(id="runtime", name="runtime", config={"protocols": [str(REFUND)]}),
        Entry(
            id="sched",
            name="scheduler",
            config={
                "jobs": [
                    {
                        "name": "idle-dream",
                        "every": 0.04,
                        "when_idle": True,
                        "function": f"{__name__}:_record_callback",
                    }
                ]
            },
        ),
    ]

    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        kernel.events.on(ScheduleSkipped, lambda ev: skipped.append(ev))
        kernel.events.on(ScheduledFire, lambda ev: fired.append(ev))
        runtime = kernel.get(Runtime)

        # Occupy the runtime with an active dispatch on Refund/support.
        with runtime.assign("Refund/support", slow_support):
            customer = runtime.acting("Refund/customer")
            opening = customer.opening()
            assert opening is not None
            from charter.engine import Engine

            tx = Engine.fill(opening["templates"][0], {"returnId": "R-BUSY", "orderId": "O-2", "item": "coat", "reason": "color"})
            customer.submit(tx, by="alice")
            await asyncio.wait_for(started.wait(), timeout=2.0)

            # While active_dispatches is non-empty, idle-dream must skip.
            deadline = asyncio.get_running_loop().time() + 1.5
            while not skipped and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.02)
            assert any(ev.job == "idle-dream" and ev.reason == "busy" for ev in skipped)

            # Release the slow dispatch; once idle, idle-dream must fire!
            release.set()
            deadline = asyncio.get_running_loop().time() + 2.0
            while not fired and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.02)
            assert any(ev.job == "idle-dream" for ev in fired)
