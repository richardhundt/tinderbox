"""Multi-reader fan-out stream over the runtime's log.

    feed = Feed(runtime)
    task = asyncio.create_task(feed.run())  # single task awaits log growth for all readers
    start = feed.start("latest")            # or "earliest", or a specific offset
    async for entry in feed.follow(start, runtime.watching(role, scopes).can_see):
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


def allow_all(entry: Entry) -> bool:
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
        # Signaled and replaced whenever the log grows or the feed stops.
        self._pulse = asyncio.Event()

    # -- cursor resolution -------------------------------------------------------------

    def start(self, cursor: str | int) -> int:
        """Resolve `cursor` to a starting log offset.

        Accepts an integer offset, a decimal digit string, `"earliest"` (0), or
        `"latest"` (the current log end, reading only future appends).

        Raises:
            ValueError: If `cursor` is invalid or outside `[0, log.end()]`.
        """
        if cursor == EARLIEST:
            return 0
        end = self.log.end()
        if cursor == LATEST:
            return end
        if isinstance(cursor, str) and cursor.isascii() and cursor.isdigit():
            cursor = int(cursor)
        if isinstance(cursor, bool) or not isinstance(cursor, int):
            raise ValueError(f"a reader starts at an offset, at '{EARLIEST}' or at '{LATEST}', not at {cursor!r}")
        if cursor < 0 or cursor > end:
            raise ValueError(f"the log has no offset {cursor}")
        return cursor

    def after(self, last_offset: str) -> int:
        """Resolve the resumption offset after `last_offset`, a reader's last received offset as a string.

        Raises:
            ValueError: If `last_offset` is not a valid offset present in this log
                (for example, when reconnecting against a different log).
        """
        if not (last_offset.isascii() and last_offset.isdigit()) or int(last_offset) >= self.log.end():
            raise ValueError(f"the log has no entry at offset {last_offset!r}")
        return int(last_offset) + 1

    # -- streaming ---------------------------------------------------------------------

    async def follow(self, start: int, predicate: Callable[[Entry], bool] = allow_all) -> AsyncGenerator[Entry]:
        """Yield each entry from `start` onward admitted by `predicate`, once and in order.

        Streams existing entries first, then newly appended entries as they
        arrive. Terminates when the feed is stopped.
        """
        offset = start
        while not self._stopped:
            # Capture the pulse before reading with no await in between so an append
            # racing with the read either appears in entries or triggers this pulse.
            pulse = self._pulse
            entries = self.log.read(offset, self.batch)
            if len(entries) == 0:
                await pulse.wait()
                continue
            for entry in entries:
                if self._stopped:
                    return
                if predicate(entry):
                    yield entry
            offset = entries[-1].offset + 1
            # Yield control between batches so catch-up readers do not starve other tasks.
            await asyncio.sleep(0)

    # -- tail watcher ------------------------------------------------------------------

    async def run(self) -> None:
        """Await log growth until `stop()` is called, waking followers on each append.

        When `run` exits (including on cancellation), all active followers
        terminate.
        """
        self._stopped = False
        end = self.log.end()
        # Wake followers that started before run() so they re-read any entries already present.
        self.wake()
        try:
            while not self._stopped:
                # Offload blocking log.wait() to a single shared worker thread for all followers.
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
