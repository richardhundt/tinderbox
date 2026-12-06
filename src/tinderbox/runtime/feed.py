"""The feed, which passes the entries of the runtime's log, as they are
added, to many readers at once.

    feed = Feed(runtime)
    task = asyncio.create_task(feed.run())             # one task waits on the log for every reader
    start = feed.start("latest")                       # or "earliest", or an offset
    async for kept in feed.follow(start, runtime.watching("operator").shows):
        ...                                            # each entry that the reader may see, once, in order

A reader names the offset that it starts at and keeps its own place.
Neither the feed nor the log keeps a reader's place.  A reader that was
away comes back with the offset after the last entry that it had, and
does not miss anything.  A reader that starts at ``latest`` every time
misses the entries that were added while it was away.

Reading the log does not block, so each reader reads the log itself, from
its own offset.  Waiting for an entry that is not in the log yet does
block.  Every reader that waits is at the end of the log, whatever offset
it began at, so one task waits there and wakes all the waiting readers.
The feed does not keep anything for a reader between two reads, so a slow
reader slows only itself.

The runtime decides which reader may see which entry
(``Runtime.watching``).  The feed belongs to a service, so it does not
know HTTP.  ``tinderbox.rest`` sends the feed as server-sent events.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from typing import TYPE_CHECKING

from tinderbox.log import Entry

if TYPE_CHECKING:
    from tinderbox.runtime.runtime import Runtime

IDLE = 0.5
"""How long the feed waits for an entry, in seconds, before it checks
whether it was stopped."""

BATCH = 100
"""How many entries a reader reads at a time."""

EARLIEST = "earliest"
LATEST = "latest"


def everything(kept: Entry) -> bool:
    """Show every entry: the default of ``Feed.follow``."""
    return True


class Feed:
    """The log of *runtime*, followed by many readers.

    ``run`` is the one task that waits on the log, and each call of
    ``follow`` is a reader.  When the feed does not run, a reader gets the
    entries that the log has and then waits until the feed runs.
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
        """The offset that *given* names: an offset of the log, as an
        integer or a string of digits; ``earliest``, the start of the log;
        or ``latest``, the log's current end, so that the reader reads only
        the entries that are added from now on.  An offset that the log
        does not have raises ``ValueError``."""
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
        """The offset at which a returning reader continues: the offset
        after *last*, which is the offset of the last entry that the reader
        had, as text.  An offset at which the log does not have an entry
        raises ``ValueError``, because the reader was reading another
        log."""
        if not (last.isascii() and last.isdigit()) or int(last) >= self.log.end():
            raise ValueError(f"the log has no entry at offset {last!r}")
        return int(last) + 1

    # -- a reader ----------------------------------------------------------------------

    async def follow(self, start: int, shows: Callable[[Entry], bool] = everything) -> AsyncGenerator[Entry]:
        """Yield each entry from the offset *start* on that *shows*
        admits, once and in order: first the entries that the log has,
        then each entry as it is added.  The generator ends when the feed
        is stopped."""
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
        """Wait on the log until ``stop``, and wake each reader when the
        log has grown.  When ``run`` ends, also when it is cancelled, each
        reader ends."""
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
        """End each reader at once, and have ``run`` end within ``idle``
        seconds, because ``stop`` does not cut the wait on the log.  A stop
        applies to the current run only: a feed that is run again after
        ``stop`` runs."""
        self._stopped = True
        self.wake()

    def wake(self) -> None:
        """Have each reader that waits look at the log again.  ``run`` calls
        this when the log has grown."""
        pulse, self._pulse = self._pulse, asyncio.Event()
        pulse.set()
