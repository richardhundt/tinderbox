"""Multi-reader fan-out stream over the runtime's log.

    feed = Feed(runtime)
    task = asyncio.create_task(feed.run())  # single task awaits log growth for all readers
    start = feed.start("latest")            # or "earliest", or a specific offset
    async for kept in feed.follow(start, runtime.watching(role, scopes).shows):
        ...                                 # each visible entry, once, in order

Readers supply their starting offset and track their own cursor; neither the
feed nor the log persists reader positions. A reconnecting reader resumes from
the offset after its last received entry without missing anything, whereas
starting at `latest` skips entries appended while disconnected.

Because log reads are non-blocking, each follower reads directly from its own
offset. Only waiting at the tail of the log blocks, so one shared task waits at
the tail and wakes all waiting followers on growth. No per-reader state is
buffered between reads, so a slow follower affects only itself.

Entry visibility is controlled by `Runtime.watching`. As a service-layer
component, `Feed` has no HTTP knowledge; `tinderbox.rest` exposes it as
server-sent events.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from typing import TYPE_CHECKING

from tinderbox.log import Entry

if TYPE_CHECKING:
    from tinderbox.runtime.runtime import Runtime

IDLE = 0.5
"""Seconds `Feed.run` waits for log growth before re-checking for shutdown."""

BATCH = 100
"""Maximum log entries fetched per batch by a follower."""

EARLIEST = "earliest"
LATEST = "latest"


def everything(kept: Entry) -> bool:
    """Default visibility predicate for `Feed.follow` that admits every entry."""
    return True


class Feed:
    """Fan-out stream over `runtime.log` supporting multiple concurrent followers.

    `run` is the single task waiting on log growth; each `follow` call is an
    independent follower. If `run` is not active, a follower drains existing
    entries and blocks until `run` starts.
    """

    def __init__(self, runtime: Runtime, *, idle: float = IDLE, batch: int = BATCH) -> None:
        self.runtime = runtime
        self.log = runtime.log
        self.idle = idle
        self.batch = batch
        self._stopped = False
        # Set, and replaced by a new one, each time the log has grown and when the feed is stopped.
        self._pulse = asyncio.Event()

    # -- where a reader starts ---------------------------------------------------------

    def start(self, given: str | int) -> int:
        """Resolve `given` to a starting log offset.

        Accepts an integer offset, a decimal digit string, `"earliest"` (0), or
        `"latest"` (the current log end, reading only future appends).

        Raises:
            ValueError: If `given` is invalid or outside `[0, log.end()]`.
        """
        if given == EARLIEST:
            return 0
        end = self.log.end()
        if given == LATEST:
            return end
        if isinstance(given, str) and given.isascii() and given.isdigit():
            given = int(given)
        if isinstance(given, bool) or not isinstance(given, int):
            raise ValueError(f"a reader starts at an offset, at '{EARLIEST}' or at '{LATEST}', not at {given!r}")
        if given < 0 or given > end:
            raise ValueError(f"the log has no offset {given}")
        return given

    def after(self, last: str) -> int:
        """Resolve the resumption offset after `last`, a reader's last received offset as a string.

        Raises:
            ValueError: If `last` is not a valid offset present in this log
                (for example, when reconnecting against a different log).
        """
        if not (last.isascii() and last.isdigit()) or int(last) >= self.log.end():
            raise ValueError(f"the log has no entry at offset {last!r}")
        return int(last) + 1

    # -- a reader ----------------------------------------------------------------------

    async def follow(self, start: int, shows: Callable[[Entry], bool] = everything) -> AsyncGenerator[Entry]:
        """Yield each entry from `start` onward admitted by `shows`, once and in order.

        Streams existing entries first, then newly appended entries as they
        arrive. Terminates when the feed is stopped.
        """
        offset = start
        while not self._stopped:
            # The pulse is taken before the read, with nothing awaited between: an entry that
            # is added after the read sets this pulse, and one that was added before it is read.
            pulse = self._pulse
            entries = self.log.read(offset, self.batch)
            if len(entries) == 0:
                await pulse.wait()
                continue
            for kept in entries:
                if self._stopped:
                    return
                if shows(kept):
                    yield kept
            offset = entries[-1].offset + 1
            # A reader with much to catch up on lets the others run between two batches.
            await asyncio.sleep(0)

    # -- the one task that waits -------------------------------------------------------

    async def run(self) -> None:
        """Await log growth until `stop()` is called, waking followers on each append.

        When `run` exits (including on cancellation), all active followers
        terminate.
        """
        self._stopped = False
        end = self.log.end()
        # A reader that began before this task did may wait for an entry that is there by now: it looks again.
        self.wake()
        try:
            while not self._stopped:
                # The log's wait blocks, so it has a thread: the one thread of the feed, however many read.
                if await asyncio.to_thread(self.log.wait, end, self.idle):
                    end = self.log.end()
                    self.wake()
        finally:
            self._stopped = True
            self.wake()

    def stop(self) -> None:
        """Stop all active followers immediately and signal `run` to exit within `idle` seconds.

        Does not interrupt an in-flight blocking wait on the log. Applies only
        to the current run; `run()` may be called again afterward.
        """
        self._stopped = True
        self.wake()

    def wake(self) -> None:
        """Wake all waiting followers so they re-read the log; called by `run` on log growth."""
        pulse, self._pulse = self._pulse, asyncio.Event()
        pulse.set()
