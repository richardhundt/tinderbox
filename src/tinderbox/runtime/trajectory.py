"""Recorder service persisting per-turn agent activity and fanning it out to followers.

    recorder = Recorder(runtime, SqliteTrajectories.create("trajectories.sqlite"))
    with recorder.listening(runtime.events):
        await runtime.run()
    recorder.runs("Refund/support", {"returnId": "R-1"})  # runs per dispatch, with events
    async for kept in recorder.follow(recorder.start("latest")): ...

`Recorder` subscribes to two runtime events (`signals`):
    - `AgentEvent`: carries a single AG-UI event from an agent; the first event
      for a turn opens a new `Run`.
    - `AskEnded`: closes the open `Run` with the causing log offset, attempt
      number, and either the sent message offset or failure details—correlating
      trajectories with the log by shared keys rather than timestamps.

Recorded trajectories are telemetry (decision 0002): no component makes
decisions from them, and storage failures never fail a turn because the runtime
logs listener errors without propagating them. Runs older than `keep` are
pruned; if `keep` is `None`, runs are retained indefinitely.

Reading recorded events requires `trajectory.events:read`, because events can
contain tool outputs fetched under an agent's own scopes.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from tinderbox.host import Asked
from firebox import Events
from tinderbox.runtime.signals import AgentEvent, AskEnded
from tinderbox.trajectory import Kept, Run, Trajectories, TurnName

if TYPE_CHECKING:
    from tinderbox.runtime.runtime import Runtime

OWNER = "trajectory"
"""Namespace prefix for trajectory nouns (forming `trajectory.events`)."""
NOUNS = frozenset({"events"})
EVENTS = f"{OWNER}.events"
"""Gate noun for recorded trajectory events; reading requires `trajectory.events:read`."""

BATCH = 100
"""Maximum trajectory events fetched per batch by a follower."""

EARLIEST = "earliest"
LATEST = "latest"

RESULT = "TOOL_CALL_RESULT"


class Recorder:
    """Persists agent activity from `runtime` in `store` and streams it to followers.

    Args:
        runtime: Runtime whose agent events are recorded.
        store: Backing `Trajectories` store.
        roles: Protocol-qualified role names to record; if `None`, records all
            roles.
        longest: Maximum characters retained per tool result; if `None`, stores
            full results. Raises `ValueError` if less than 1.
        keep: Retention window after a run ends; if `None`, retains runs
            indefinitely. Raises `ValueError` if non-positive.
        clock: Callable returning current epoch seconds (defaults to `time.time`).
        batch: Maximum events fetched per read batch in `follow()`.

    Subclass hooks:
        - `kept(protocol, role)`: decide whether a role's turns are recorded.
        - `fitted(event)`: transform or truncate an event before storage.
        - `outcome(asked)`: build the outcome payload stored on run completion.
    """

    def __init__(
        self,
        runtime: Runtime,
        store: Trajectories,
        *,
        roles: Collection[str] | None = None,
        longest: int | None = None,
        keep: timedelta | None = None,
        clock: Callable[[], float] = time.time,
        batch: int = BATCH,
    ) -> None:
        if longest is not None and longest < 1:
            raise ValueError("the most that is kept of a tool's result is 1 character or more")
        if keep is not None and keep <= timedelta(0):
            raise ValueError("a run is kept for some time, or for ever")
        self.runtime = runtime
        self.store = store
        for name in roles or ():
            runtime.role(name)
        self.roles = None if roles is None else set(roles)
        self.longest = longest
        self.keep = keep
        self.clock = clock
        self.batch = batch
        self._stopped = False
        # Set, and replaced by a new one, each time something is kept and when the recorder is stopped.
        self._pulse = asyncio.Event()

    # -- a listener of the runtime's events ---------------------------------------------

    @contextmanager
    def listening(self, events: Events) -> Iterator[None]:
        """Subscribe `heard` to `AgentEvent` and `ended` to `AskEnded` on `events` while active."""
        offs = [events.on(AgentEvent, self.heard), events.on(AskEnded, self.ended)]
        try:
            yield
        finally:
            for off in offs:
                off()

    def heard(self, did: AgentEvent) -> None:
        """Store an `AgentEvent` if its role is recorded, then wake waiting followers."""
        turn = did.turn
        if not self.kept(turn["protocol"], turn["role"]):
            return
        self.store.add(self.runtime.turn_name(turn), self.fitted(did.event), at=self.clock())
        self.wake()

    def ended(self, ended: AskEnded) -> None:
        """Finalize the open run for a completed dispatch, then prune and wake followers.

        Non-agent actors (such as plain functions) emit no `AgentEvent` and have
        no open run, so this is a no-op for their dispatches.
        """
        asked = ended.asked
        if not self.kept(asked["protocol"], asked["role"]):
            return
        if self.store.finish(TurnName(asked["protocol"], asked["role"], asked["keys"]), self.outcome(asked), at=self.clock()) is not None:
            self.prune()
            self.wake()

    def kept(self, protocol: str, role: str) -> bool:
        """Return whether turns for `(protocol, role)` (by protocol hash) are recorded."""
        return self.roles is None or self.runtime.name(protocol, role) in self.roles

    def fitted(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """Return a copy of `event` prepared for storage, truncating `TOOL_CALL_RESULT` content to `longest` characters.

        Truncated content includes a suffix stating how many characters were omitted.
        """
        content = event.get("content")
        if self.longest is None or event.get("type") != RESULT or not isinstance(content, str) or len(content) <= self.longest:
            return dict(event)
        return {**event, "content": f"{content[: self.longest]}… ({len(content) - self.longest} more characters are not kept)"}

    def outcome(self, asked: Asked) -> dict[str, Any]:
        """Build the run outcome payload from `asked`.

        Includes the causing entry offset and attempt number, plus either
        failure details, the accepted message offset and name, or engine
        refusal details.
        """
        outcome: dict[str, Any] = {"cause": asked["cause"], "attempt": asked["attempt"]}
        failed, submitted = asked["failed"], asked["submitted"]
        if failed is not None:
            return {**outcome, "error": failed["error"], "why": failed["why"], "again": failed["again"]}
        if submitted is not None:
            judged = submitted["outcome"]
            outcome["offset"] = submitted["offset"]
            if judged["outcome"] == "accepted":
                outcome["message"] = judged.get("message")
            else:
                outcome["refused"] = dict(judged)
        return outcome

    def prune(self) -> int:
        """Prune runs that ended longer ago than `keep` and return the count removed (0 if `keep` is `None`)."""
        if self.keep is None:
            return 0
        return self.store.prune(self.clock() - self.keep.total_seconds())

    # -- reading -----------------------------------------------------------------------

    def turn(self, role: str, keys: Mapping[str, Any]) -> TurnName:
        """Build a `TurnName` from a protocol-qualified `role` name and enactment `keys`."""
        protocol, name = self.runtime.role(role)
        return TurnName(protocol.content_hash, name, keys)

    def runs(self, role: str, keys: Mapping[str, Any]) -> list[Run]:
        """Return all recorded runs for `role` in enactment `keys`, in order, with their events."""
        return self.store.runs(self.turn(role, keys))

    def start(self, given: str | int) -> int:
        """Resolve `given` to a starting event sequence number (`place`).

        Accepts an integer, a decimal digit string, `"earliest"` (0), or
        `"latest"` (current `store.end()`, reading only future events). Values
        before the earliest unpruned event are accepted and skip pruned events.

        Raises:
            ValueError: If `given` is invalid, negative, or past `store.end()`.
        """
        if given == EARLIEST:
            return 0
        end = self.store.end()
        if given == LATEST:
            return end
        if isinstance(given, str) and given.isascii() and given.isdigit():
            given = int(given)
        if isinstance(given, bool) or not isinstance(given, int):
            raise ValueError(f"a reader starts at a place, at '{EARLIEST}' or at '{LATEST}', not at {given!r}")
        if given < 0 or given > end:
            raise ValueError(f"no event was kept at place {given}")
        return given

    def after(self, last: str) -> int:
        """Resolve the resumption sequence number after `last` (the last received event's `place` as a string).

        Raises:
            ValueError: If `last` is not a valid sequence number below `store.end()`.
        """
        if not (last.isascii() and last.isdigit()) or int(last) >= self.store.end():
            raise ValueError(f"no event was kept at place {last!r}")
        return int(last) + 1

    async def follow(self, start: int, turn: TurnName | None = None) -> AsyncGenerator[Kept]:
        """Yield stored events from sequence number `start` onward, once and in order.

        Streams existing events first, then live appends until `stop()` is
        called. If `turn` is provided, yields only events belonging to `turn`.
        """
        place = start
        while not self._stopped:
            # The pulse is taken before the read, with nothing awaited between.
            pulse = self._pulse
            events = self.store.read(place, self.batch, turn)
            if len(events) == 0:
                await pulse.wait()
                continue
            for kept in events:
                if self._stopped:
                    return
                yield kept
            place = events[-1].place + 1
            await asyncio.sleep(0)

    def stop(self) -> None:
        """Terminate all active followers immediately."""
        self._stopped = True
        self.wake()

    def wake(self) -> None:
        """Wake all waiting followers so they re-read the store."""
        pulse, self._pulse = self._pulse, asyncio.Event()
        pulse.set()
