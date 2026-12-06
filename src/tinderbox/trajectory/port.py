"""Trajectory data models and storage port (`Trajectories`)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

CUT = "Cut"
"""Error `code` recorded when closing a run left open because the process stopped mid-execution."""


def _text(keys: Mapping[str, Any]) -> str:
    return json.dumps(dict(keys), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True)
class TurnName:
    """Canonical identifier for a turn across dispatch attempts.

    Retrying a turn reuses the same `TurnName`, with each attempt recorded as
    its own `Run`.

    Attributes:
        protocol: Protocol content hash.
        role: Local role name within the protocol.
        keys: Enactment entry keys.
    """

    protocol: str
    role: str
    keys: Mapping[str, Any] = field(hash=False)

    @property
    def enactment(self) -> str:
        """Canonical JSON string of `keys`, invariant to key order."""
        return _text(self.keys)

    @property
    def thread(self) -> str:
        """Canonical string identifying the turn for AG-UI's `threadId`."""
        return f"{self.protocol}/{self.role}/{self.enactment}"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, TurnName) and (self.protocol, self.role, self.enactment) == (other.protocol, other.role, other.enactment)

    def __hash__(self) -> int:
        return hash((self.protocol, self.role, self.enactment))


@dataclass(frozen=True)
class StoredEvent:
    """A single persisted trajectory event.

    Attributes:
        place: Monotonic sequence number across all events in the store.
        run: ID of the owning run.
        at: Storage timestamp in epoch seconds.
        turn: Turn identifier for the owning run.
        event: JSON-serialized AG-UI event payload.
    """

    place: int
    run: int
    at: float
    turn: TurnName
    event: dict[str, Any]


@dataclass(frozen=True)
class Run:
    """Record of one dispatch attempt for a turn.

    `ended` and `outcome` are `None` while the agent is still working.

    Attributes:
        run: Monotonic run ID.
        turn: Turn identifier.
        began: Run start timestamp in epoch seconds.
        ended: Run end timestamp in epoch seconds, or `None` if still open.
        outcome: Dispatch outcome payload, or `None` if still open.
        events: Ordered list of persisted `StoredEvent` entries for this run.
    """

    run: int
    turn: TurnName
    began: float
    ended: float | None
    outcome: dict[str, Any] | None
    events: list[StoredEvent]


class Trajectories(Protocol):
    """Storage port for per-turn agent trajectories (`docs/trajectory.md`).

    No component makes protocol decisions from this store, so runs can be
    pruned and the store can be deleted while the deployment is stopped.
    """

    def add(self, turn: TurnName, event: Mapping[str, Any], *, at: float | None = None) -> StoredEvent:
        """Append `event` to the open run of `turn`, opening one with `RUN_STARTED` first if absent."""
        ...

    def finish(self, turn: TurnName, outcome: Mapping[str, Any], *, at: float | None = None) -> StoredEvent | None:
        """Close the open run of `turn` with `outcome`.

        Appends `RUN_ERROR` if `outcome` contains an `error` key, or
        `RUN_FINISHED` otherwise. Returns `None` without writing if `turn` has
        no open run.
        """
        ...

    def cut(self, *, at: float | None = None) -> int:
        """Close all open runs as interrupted (`CUT`) and return how many were closed."""
        ...

    def runs(self, turn: TurnName) -> list[Run]:
        """Return all runs of `turn` in order, each with its events."""
        ...

    def read(self, start: int, limit: int, turn: TurnName | None = None) -> list[StoredEvent]:
        """Return up to `limit` events in order from sequence number `start` onward.

        If `turn` is given, returns only events belonging to `turn`.
        """
        ...

    def end(self) -> int:
        """Return the next sequence number after the last event ever stored."""
        ...

    def prune(self, before: float) -> int:
        """Delete all runs that ended before `before` along with their events, leaving open runs untouched.

        Returns:
            The number of runs removed.
        """
        ...

    def close(self) -> None: ...
