"""The data that a store of trajectories keeps, and the port of such a
store."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

CUT = "Cut"
"""The ``code`` of the error that ends a run that was still open because
the process stopped while the agent worked."""


def _text(keys: Mapping[str, Any]) -> str:
    return json.dumps(dict(keys), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True)
class TurnName:
    """The name of a turn: the hash of the protocol, the role, and the
    value of each entry key of the enactment.  A turn that is asked again
    keeps the same name, and each ask is a run of the turn."""

    protocol: str
    role: str
    keys: Mapping[str, Any] = field(hash=False)

    @property
    def enactment(self) -> str:
        """The keys as one text, which is the same for the same keys in any
        order."""
        return _text(self.keys)

    @property
    def thread(self) -> str:
        """The turn as one text, for AG-UI's ``threadId``."""
        return f"{self.protocol}/{self.role}/{self.enactment}"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, TurnName) and (self.protocol, self.role, self.enactment) == (other.protocol, other.role, other.enactment)

    def __hash__(self) -> int:
        return hash((self.protocol, self.role, self.enactment))


@dataclass(frozen=True)
class Kept:
    """One event as a store keeps it: its place among all the events in
    the store, the run that it belongs to, the time when the store kept
    it, the run's turn, and the AG-UI event itself."""

    place: int
    run: int
    at: float
    turn: TurnName
    event: dict[str, Any]


@dataclass(frozen=True)
class Run:
    """One ask of a turn: the run's number, the turn, when the run began
    and ended, the outcome of the ask, and the run's events in order.
    ``ended`` and ``outcome`` are ``None`` while the agent is working."""

    run: int
    turn: TurnName
    began: float
    ended: float | None
    outcome: dict[str, Any] | None
    events: list[Kept]


class Trajectories(Protocol):
    """A store of what agents did, by turn.  No component makes a decision
    from this store, so it can be pruned, and it can be deleted while the
    deployment is not running (``docs/trajectory.md``)."""

    def add(self, turn: TurnName, event: Mapping[str, Any], *, at: float | None = None) -> Kept:
        """Store *event* in the open run of *turn*.  When *turn* does not
        have an open run, the store first opens one, which begins with
        ``RUN_STARTED``."""
        ...

    def finish(self, turn: TurnName, outcome: Mapping[str, Any], *, at: float | None = None) -> Kept | None:
        """End the open run of *turn* with *outcome*, the outcome of the
        ask.  The run ends with ``RUN_ERROR`` when *outcome* has an
        ``error``, and with ``RUN_FINISHED`` otherwise.  When *turn* does
        not have an open run, return ``None`` and do not store anything."""
        ...

    def cut(self, *, at: float | None = None) -> int:
        """End each open run as cut off, and return the number of runs that
        were open."""
        ...

    def runs(self, turn: TurnName) -> list[Run]:
        """Return the runs of *turn*, in order, each with its events."""
        ...

    def read(self, start: int, limit: int, turn: TurnName | None = None) -> list[Kept]:
        """Return at most *limit* events, in order, from the place *start*
        on.  When *turn* is given, return only the events of *turn*."""
        ...

    def end(self) -> int:
        """Return the place after the last event that the store ever
        kept."""
        ...

    def prune(self, before: float) -> int:
        """Remove each run that ended before the time *before*, with all
        its events.  An open run stays.  Return the number of runs that
        were removed."""
        ...

    def close(self) -> None: ...
