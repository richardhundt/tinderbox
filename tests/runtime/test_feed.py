"""The feed of the runtime's log (``docs/runtime.md``, EVENT-1 to EVENT-4):
many readers, each from its own offset, and one task that waits for them
all.  Over HTTP it is EVENT-5 to EVENT-7 (``tests/rest/test_events.py``).
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncIterator, Callable
from typing import Any
from contextlib import asynccontextmanager

import pytest
from charter.model.protocol import Protocol
from runtime_data import DESK, ACTORS, QUICK, Flaky, done, assigned, until
from test_runtime import running

from tinderbox.host import RetryPolicy
from tinderbox.log import Entry, SqliteLog
from tinderbox.gate import Scopes
from tinderbox.runtime import Feed, OperatorClient, RoleClient, Runtime, UnauthorizedRoleError


@asynccontextmanager
async def fed(feed: Feed) -> AsyncIterator[asyncio.Task[None]]:
    """*feed*, running as a task until the block is left."""
    task = asyncio.create_task(feed.run())
    try:
        yield task
    finally:
        feed.stop()
        async with asyncio.timeout(5):
            await asyncio.wait({task})


class Reader:
    """A reader of a feed, as a task: what it has read so far."""

    def __init__(self, feed: Feed, start: int, shows: Callable[[Entry], bool] | None = None) -> None:
        self.offsets: list[int] = []
        self.entries: list[Entry] = []
        self.task = asyncio.create_task(self._read(feed.follow(start, shows) if shows is not None else feed.follow(start)))

    async def _read(self, entries: AsyncIterator[Entry]) -> None:
        async for kept in entries:
            self.offsets.append(kept.offset)
            self.entries.append(kept)

    async def has(self, offsets: list[int]) -> None:
        await until(lambda: self.offsets == offsets or len(self.offsets) > len(offsets))
        assert self.offsets == offsets


class Watched:
    """A log that notes each read.  It can do something right after a read
    that found nothing, once: what another writer does at that moment."""

    def __init__(self, log: SqliteLog) -> None:
        self.log = log
        self.reads: list[tuple[int, int]] = []
        self.then: Callable[[], object] | None = None

    def append(self, value: Any) -> int:
        return self.log.append(value)

    def read(self, start: int, limit: int) -> list[Entry]:
        self.reads.append((start, limit))
        entries = self.log.read(start, limit)
        if len(entries) == 0 and self.then is not None:
            then, self.then = self.then, None
            then()
        return entries

    def end(self) -> int:
        return self.log.end()

    def wait(self, offset: int, timeout: float) -> bool:
        return self.log.wait(offset, timeout)


def test_event_1_a_reader_starts_at_an_offset_at_the_start_or_at_the_end(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund])
    feed = Feed(runtime)
    assert feed.runtime is runtime and feed.log is log
    # An empty log: the start and the end are one offset.
    assert (feed.start("earliest"), feed.start("latest"), feed.start(0), feed.start("0")) == (0, 0, 0, 0)
    DESK.begin(runtime.host, refund, 2)
    assert log.end() == 5
    # The start of the log; its end now; an offset of it, as a number or as its digits.  The end is an offset to start at.
    assert (feed.start("earliest"), feed.start("latest")) == (0, 5)
    assert [feed.start(given) for given in (0, 3, 5, "0", "3", "5", "005")] == [0, 3, 5, 0, 3, 5, 5]
    # An offset that the log does not have.
    for wrong in (6, "6", -1, 400):
        with pytest.raises(ValueError, match=f"the log has no offset {wrong}"):
            feed.start(wrong)
    # What is no place to start.
    for wrong in ("", "newest", "-1", "1.5", "٣", " 3", True, 1.0, None):
        with pytest.raises(ValueError, match="a reader starts at an offset, at 'earliest' or at 'latest'"):
            feed.start(wrong)  # type: ignore[arg-type]

    # A reader that comes back goes on after the last entry that it had.
    assert [feed.after(last) for last in ("0", "2", "4")] == [1, 3, 5]
    # An entry that the log does not have: the reader was reading another log.
    for wrong in ("5", "40", "-1", "", "three", "٣", "1.0"):
        with pytest.raises(ValueError, match="the log has no entry at offset"):
            feed.after(wrong)


async def test_event_2_each_reader_reads_from_its_own_offset_what_is_there_and_what_comes(log: SqliteLog, refund: Protocol) -> None:
    watched = Watched(log)
    runtime = Runtime(watched, [refund])
    feed = Feed(runtime, idle=QUICK, batch=3)
    DESK.begin(runtime.host, refund, 4)
    assert log.end() == 9
    # A reader reads a batch at a time: nine entries in batches of three are three reads.
    watched.reads.clear()
    assert [kept.offset async for kept in until_the_end(feed, 0, 9)] == list(range(9))
    assert [read for read in watched.reads if read[1] == 3] == [(0, 3), (3, 3), (6, 3)]
    async with fed(feed):
        # Three readers, each from its own offset: the start, the middle, and the end.
        whole, middle, last = Reader(feed, feed.start("earliest")), Reader(feed, feed.start(6)), Reader(feed, feed.start("latest"))
        # What the log has, in order, across more than one batch; the reader at the end has nothing yet.
        await whole.has(list(range(9)))
        await middle.has([6, 7, 8])
        assert last.offsets == []
        assert [kept.value for kept in whole.entries] == [kept.value for kept in log.read(0, 9)]
        # What comes while they follow reaches each of them, once.
        DESK.begin(runtime.host, refund, 5)
        await whole.has(list(range(11)))
        await middle.has([6, 7, 8, 9, 10])
        await last.has([9, 10])
        # A reader that was away comes back after the last entry that it had, and misses nothing.
        last.task.cancel()
        DESK.begin(runtime.host, refund, 6)
        back = Reader(feed, feed.after("10"))
        await back.has([11, 12])
        await whole.has(list(range(13)))
        # One that comes back at the end misses what was added while it was away.
        late = Reader(feed, feed.start("latest"))
        DESK.begin(runtime.host, refund, 7)
        await late.has([13, 14])
        # A reader that left takes nothing with it: the others go on.
        middle.task.cancel()
        await asyncio.wait({middle.task})
        DESK.begin(runtime.host, refund, 8)
        await whole.has(list(range(17)))
        await back.has([11, 12, 13, 14, 15, 16])


async def until_the_end(feed: Feed, start: int, end: int) -> AsyncIterator[Entry]:
    """The entries of *feed* from *start* up to the offset *end*."""
    entries = feed.follow(start)
    async for kept in entries:
        yield kept
        if kept.offset + 1 == end:
            break
    await entries.aclose()


async def test_event_3_an_operator_sees_each_entry_and_a_role_the_entries_of_its_own_messages(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund], idle=QUICK, policy=RetryPolicy(transient=(Flaky,), attempts=1))
    every = Scopes(["runtime.log:read"])
    # With the scope to read the log a role watches every entry, whether or not it is a role of a protocol.
    assert isinstance(runtime.watching("operator", every), OperatorClient) and isinstance(runtime.watching("Refund/finance", every), OperatorClient)
    # Without it a role of a protocol watches as that role.  No other scope is that one: none on an entity type or
    # with a `*` for the noun, none on another noun of the runtime, and to write the log is not to read it.
    other = Scopes(["*:read", "*:*", "Order:read", "runtime.parked:read", "runtime.consumers:read", "runtime.log:write"])
    for held in (Scopes(), other):
        support = runtime.watching("Refund/support", held)
        assert isinstance(support, RoleClient) and support.name == "Refund/support"
        # What is neither watches nothing.
        for name in ("support", "Order/buyer", "admin", "operator", ""):
            with pytest.raises(UnauthorizedRoleError):
                runtime.watching(name, held)

    # One return runs to its end.  Then two more begin, and the carrier's endpoint is down: its turn is parked.
    def carrier(turn: object) -> object:
        raise Flaky("the endpoint is down")

    DESK.begin(runtime.host, refund, 1)
    with assigned(runtime, ACTORS):
        async with running(runtime):
            await until(lambda: done(refund, log) == ["R-1"])
    DESK.begin(runtime.host, refund, 3)
    with assigned(runtime, {**ACTORS, "carrier": carrier}):
        async with running(runtime):
            await until(lambda: len(runtime.parked()) == 1)
    kept = log.read(0, 200)
    turns = [one.offset for one in kept if one.value["form"] == "host.turn/1"]
    assert len(turns) == 1

    # An operator sees each entry, the parked turn among them.
    operator = runtime.watching("operator", every)
    assert all(operator.can_see(one) for one in kept)
    # Whoever operates without the scope to read the log is shown no entry.
    assert not any(runtime.operating(other).can_see(one) for one in kept)
    # A role sees the entries of the messages that it sent or received, and no other: nothing of another role, no parked turn.
    for name in ("support", "customer", "carrier", "payments", "finance"):
        role = runtime.acting(f"Refund/{name}")
        seen = [one for one in kept if role.can_see(one)]
        assert all(one.value["form"] == "host.entry/1" and one.value["role"] == name for one in seen)
        # Finance takes no part in a return that is not escalated; each of the others sees something.
        assert (len(seen) > 0) == (name != "finance")
        assert [one.offset for one in seen] == [one.offset for one in kept if one.value.get("role") == name and one.value["form"] == "host.entry/1"]
    # Each entry of a message is seen by exactly one role: its sender, or its receiver (turn and protocol entries by none).
    non_messages = {one.offset for one in kept if one.value["form"] != "host.entry/1"}
    roles = [runtime.acting(f"Refund/{name}") for name in ("support", "customer", "carrier", "payments", "finance")]
    assert all(sum(role.can_see(one) for role in roles) == (0 if one.offset in non_messages else 1) for one in kept)
    # What is no entry of a host is seen by no role.
    assert not support.can_see(Entry(0, "a line of text")) and not support.can_see(Entry(0, {"form": "host.entry/1", "role": "support"}))
    assert not support.can_see(Entry(0, {"form": "host.entry/1", "role": "support", "message": {"protocol": "sha256:another"}}))

    # The feed gives a reader what its role is shown, and passes over the rest.
    feed = Feed(runtime, idle=QUICK)
    async with fed(feed):
        everything, desk = Reader(feed, 0, operator.can_see), Reader(feed, 0, support.can_see)
        await everything.has([one.offset for one in kept])
        await desk.has([one.offset for one in kept if support.can_see(one)])
        assert 0 < len(desk.offsets) < len(everything.offsets)


async def test_event_4_one_task_waits_for_every_reader_and_a_stop_ends_them_at_once(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund])
    feed = Feed(runtime, idle=0.3)
    DESK.begin(runtime.host, refund, 1)
    async with fed(feed) as task:
        one = Reader(feed, feed.start("latest"))
        await asyncio.sleep(0.05)
        threads = threading.active_count()
        # Forty more readers at the end take no thread: the one task waits for all of them.
        many = [Reader(feed, feed.start("latest")) for _ in range(40)]
        await asyncio.sleep(0.05)
        assert threading.active_count() == threads
        DESK.begin(runtime.host, refund, 2)
        for reader in (one, *many):
            await reader.has([3, 4])

        # A stop ends each reader at once, well within the ``idle`` of the feed; the run ends within it.
        before = time.monotonic()
        feed.stop()
        async with asyncio.timeout(1):
            await asyncio.wait([reader.task for reader in (one, *many)])
        assert time.monotonic() - before < 0.2 and all(reader.task.exception() is None for reader in (one, *many))
        async with asyncio.timeout(1):
            await asyncio.wait({task})
        assert task.exception() is None
        # A reader of a feed that was stopped gets nothing.
        assert [kept async for kept in feed.follow(0)] == []

    # A stop ends a reader in the middle of what it has read: it gets no entry after it.
    async with fed(feed):
        await asyncio.sleep(0.02)  # the run has begun
        entries = feed.follow(0)
        assert (await anext(entries)).offset == 0
        feed.stop()
        assert [kept async for kept in entries] == []
    # A run that ends by being cancelled ends its readers as a stop does.
    cut = asyncio.create_task(feed.run())
    waiting = Reader(feed, feed.start("latest"))
    await asyncio.sleep(0.05)
    cut.cancel()
    async with asyncio.timeout(1):
        await asyncio.wait({waiting.task, cut})
    assert cut.cancelled() and waiting.task.exception() is None and waiting.offsets == []

    # Run again, the feed gives what the log has and what comes.
    async with fed(feed):
        again = Reader(feed, 0)
        await again.has([0, 1, 2, 3, 4])
        DESK.begin(runtime.host, refund, 3)
        await again.has([0, 1, 2, 3, 4, 5, 6])
    # An entry that is added right after a reader found none is not missed: the reader looks again.  Here the entry
    # is added, and the readers woken, at the moment after the read; no task runs, so nothing else wakes the reader.
    watched = Watched(log)
    still = Feed(Runtime(watched, [refund]))

    def another_writer() -> None:
        DESK.begin(runtime.host, refund, 4)
        still.wake()

    watched.then = another_writer
    prompt = Reader(still, still.start("latest"))
    await prompt.has([7, 8])
    prompt.task.cancel()
    # A reader that began before the feed ran is woken when it runs.
    feed = Feed(runtime, idle=QUICK)
    early = Reader(feed, feed.start("latest"))
    await asyncio.sleep(0.02)
    async with fed(feed):
        DESK.begin(runtime.host, refund, 5)
        await early.has([9, 10])
