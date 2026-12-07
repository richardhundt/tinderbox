"""Recorder service persisting per-turn agent activity and fanning it out to followers.

    recorder = Recorder(runtime, SqliteTrajectories.create("trajectories.sqlite"))
    with recorder.listening(runtime.events):
        await runtime.run()
    recorder.runs("Refund/support", {"returnId": "R-1"})  # runs per dispatch, with events
    async for stored in recorder.follow(recorder.start("latest")): ...

`Recorder` subscribes to two runtime events (`signals`):
    - `AgentEvent`: carries a single AG-UI event from an agent; the first event
      for a turn opens a new `Run`.
    - `DispatchFinished`: closes the open `Run` with the causing log offset,
      attempt number, and either the sent message offset or failure details—
      correlating trajectories with the log by shared keys rather than
      timestamps.

Recorded trajectories are telemetry (decision 0002): no component makes
decisions from them, and storage failures never fail a turn because the runtime
logs listener errors without propagating them. Runs older than `retention` are
pruned; if `retention` is `None`, runs are retained indefinitely.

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

from tinderbox.actors import HARNESS, USAGE
from tinderbox.host import DispatchResult
from firebox import Events
from tinderbox.runtime.signals import AgentEvent, DispatchFinished
from tinderbox.trajectory import Run, StoredEvent, Trajectories, TurnName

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
CUSTOM = "CUSTOM"
USAGE_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "requests", "tool_calls")


class Recorder:
    """Persists agent activity from `runtime` in `store` and streams it to followers.

    Args:
        runtime: Runtime whose agent events are recorded.
        store: Backing `Trajectories` store.
        roles: Protocol-qualified role names to record; if `None`, records all
            roles.
        max_result_chars: Maximum characters retained per tool result; if
            `None`, stores full results. Raises `ValueError` if less than 1.
        retention: Retention window after a run ends; if `None`, retains runs
            indefinitely. Raises `ValueError` if non-positive.
        clock: Callable returning current epoch seconds (defaults to `time.time`).
        batch: Maximum events fetched per read batch in `follow()`.

    Subclass hooks:
        - `should_record(protocol, role)`: decide whether a role's turns are recorded.
        - `truncate_event(event)`: transform or truncate an event before storage.
        - `build_outcome(result)`: build the outcome payload stored on run completion.
    """

    def __init__(
        self,
        runtime: Runtime,
        store: Trajectories,
        *,
        roles: Collection[str] | None = None,
        max_result_chars: int | None = None,
        retention: timedelta | None = None,
        clock: Callable[[], float] = time.time,
        batch: int = BATCH,
    ) -> None:
        if max_result_chars is not None and max_result_chars < 1:
            raise ValueError("the most that is kept of a tool's result is 1 character or more")
        if retention is not None and retention <= timedelta(0):
            raise ValueError("a run is kept for some time, or for ever")
        self.runtime = runtime
        self.store = store
        for name in roles or ():
            runtime.role(name)
        self.roles = None if roles is None else set(roles)
        self.max_result_chars = max_result_chars
        self.retention = retention
        self.clock = clock
        self.batch = batch
        self._stopped = False
        # Signaled and replaced whenever an event is stored or the recorder stops.
        self._pulse = asyncio.Event()
        # Per-open-run provenance and usage rolled up from CUSTOM "harness" / "usage" events.
        self._meta: dict[str, dict[str, Any]] = {}

    # -- event listeners ---------------------------------------------------------------

    @contextmanager
    def listening(self, events: Events) -> Iterator[None]:
        """Subscribe `on_agent_event` to `AgentEvent` and `on_dispatch_finished` to `DispatchFinished` on `events` while active."""
        offs = [events.on(AgentEvent, self.on_agent_event), events.on(DispatchFinished, self.on_dispatch_finished)]
        try:
            yield
        finally:
            for off in offs:
                off()

    def on_agent_event(self, event: AgentEvent) -> None:
        """Store an `AgentEvent` if its role is recorded, then wake waiting followers."""
        turn = event.turn
        if not self.should_record(turn["protocol"], turn["role"]):
            return
        name = self.runtime.turn_name(turn)
        self._accumulate_meta(name.thread, event.event)
        self.store.add(name, self.truncate_event(event.event), at=self.clock())
        self.wake()

    def _accumulate_meta(self, thread: str, payload: Mapping[str, Any]) -> None:
        """Roll up `harness_hash` and `usage` from AG-UI `CUSTOM` events for an active run."""
        if payload.get("type") != CUSTOM:
            return
        event_name = payload.get("name")
        value = payload.get("value")
        if not isinstance(value, Mapping):
            return
        if event_name == HARNESS:
            harness_hash = value.get("harness_hash")
            if isinstance(harness_hash, str):
                self._meta.setdefault(thread, {})["harness_hash"] = harness_hash
        elif event_name == USAGE:
            entry = self._meta.setdefault(thread, {})
            totals: dict[str, int] = entry.setdefault("usage", {field: 0 for field in USAGE_FIELDS})
            for field in USAGE_FIELDS:
                count = value.get(field)
                if isinstance(count, int) and not isinstance(count, bool):
                    totals[field] += count

    def on_dispatch_finished(self, event: DispatchFinished) -> None:
        """Finalize the open run for a completed dispatch, then prune and wake followers.

        Non-agent actors (such as plain functions) emit no `AgentEvent` and have
        no open run, so this is a no-op for their dispatches.
        """
        result = event.result
        if not self.should_record(result["protocol"], result["role"]):
            return
        name = TurnName(result["protocol"], result["role"], result["keys"])
        meta = self._meta.pop(name.thread, None)
        outcome = self.build_outcome(result)
        if meta:
            if "harness_hash" in meta:
                outcome.setdefault("harness_hash", meta["harness_hash"])
            if "usage" in meta:
                outcome.setdefault("usage", meta["usage"])
        if self.store.finish(name, outcome, at=self.clock()) is not None:
            self.prune()
            self.wake()

    def should_record(self, protocol: str, role: str) -> bool:
        """Return whether turns for `(protocol, role)` (by protocol hash) are recorded."""
        return self.roles is None or self.runtime.name(protocol, role) in self.roles

    def truncate_event(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """Return a copy of `event` prepared for storage, truncating `TOOL_CALL_RESULT` content to `max_result_chars` characters.

        Truncated content includes a suffix stating how many characters were omitted.
        """
        content = event.get("content")
        if self.max_result_chars is None or event.get("type") != RESULT or not isinstance(content, str) or len(content) <= self.max_result_chars:
            return dict(event)
        return {**event, "content": f"{content[: self.max_result_chars]}… ({len(content) - self.max_result_chars} more characters are not kept)"}

    def build_outcome(self, result: DispatchResult) -> dict[str, Any]:
        """Build the run outcome payload from `result`.

        Includes the causing entry offset and attempt number, plus either
        failure details, the accepted message offset and name, or engine
        refusal details.
        """
        outcome: dict[str, Any] = {"cause": result["cause"], "attempt": result["attempt"]}
        failed, submitted = result["failed"], result["submitted"]
        if failed is not None:
            return {**outcome, "error": failed["error"], "why": failed["why"], "retry_after": failed["retry_after"]}
        if submitted is not None:
            judged = submitted["outcome"]
            outcome["offset"] = submitted["offset"]
            if judged["outcome"] == "accepted":
                outcome["message"] = judged.get("message")
            else:
                outcome["refused"] = dict(judged)
        return outcome

    def prune(self) -> int:
        """Prune runs that ended longer ago than `retention` and return the count removed (0 if `retention` is `None`)."""
        if self.retention is None:
            return 0
        return self.store.prune(self.clock() - self.retention.total_seconds())

    # -- reading -----------------------------------------------------------------------

    def turn(self, role: str, keys: Mapping[str, Any]) -> TurnName:
        """Build a `TurnName` from a protocol-qualified `role` name and enactment `keys`."""
        protocol, name = self.runtime.role(role)
        return TurnName(protocol.content_hash, name, keys)

    def runs(self, role: str, keys: Mapping[str, Any]) -> list[Run]:
        """Return all recorded runs for `role` in enactment `keys`, in order, with their events."""
        return self.store.runs(self.turn(role, keys))

    def start(self, cursor: str | int) -> int:
        """Resolve `cursor` to a starting event sequence number (`place`).

        Accepts an integer, a decimal digit string, `"earliest"` (0), or
        `"latest"` (current `store.end()`, reading only future events). Values
        before the earliest unpruned event are accepted and skip pruned events.

        Raises:
            ValueError: If `cursor` is invalid, negative, or past `store.end()`.
        """
        if cursor == EARLIEST:
            return 0
        end = self.store.end()
        if cursor == LATEST:
            return end
        if isinstance(cursor, str) and cursor.isascii() and cursor.isdigit():
            cursor = int(cursor)
        if isinstance(cursor, bool) or not isinstance(cursor, int):
            raise ValueError(f"a reader starts at a place, at '{EARLIEST}' or at '{LATEST}', not at {cursor!r}")
        if cursor < 0 or cursor > end:
            raise ValueError(f"no event was kept at place {cursor}")
        return cursor

    def after(self, last: str) -> int:
        """Resolve the resumption sequence number after `last` (the last received event's `place` as a string).

        Raises:
            ValueError: If `last` is not a valid sequence number below `store.end()`.
        """
        if not (last.isascii() and last.isdigit()) or int(last) >= self.store.end():
            raise ValueError(f"no event was kept at place {last!r}")
        return int(last) + 1

    async def follow(self, start: int, turn: TurnName | None = None) -> AsyncGenerator[StoredEvent]:
        """Yield stored events from sequence number `start` onward, once and in order.

        Streams existing events first, then live appends until `stop()` is
        called. If `turn` is provided, yields only events belonging to `turn`.
        """
        place = start
        while not self._stopped:
            # Capture the pulse before reading with no await in between so concurrent writes are not missed.
            pulse = self._pulse
            events = self.store.read(place, self.batch, turn)
            if len(events) == 0:
                await pulse.wait()
                continue
            for stored in events:
                if self._stopped:
                    return
                yield stored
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
