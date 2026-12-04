"""What a store of trajectories keeps, and the port to one."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

CUT = "Cut"
"""The ``code`` of the error that ends a run which nobody ended: the
process stopped while the agent worked."""


def _text(keys: Mapping[str, Any]) -> str:
    return json.dumps(dict(keys), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True)
class TurnName:
    """What names a turn: the hash of the protocol, the role, and the
    value of each entry key of the enactment.  A turn that is asked again
    has the same name; each ask is a run of it."""

    protocol: str
    role: str
    keys: Mapping[str, Any] = field(hash=False)

    @property
    def enactment(self) -> str:
        """The keys as one text, the same for the same keys in any
        order."""
        return _text(self.keys)

    @property
    def thread(self) -> str:
        """The turn as AG-UI's ``threadId``: one text."""
        return f"{self.protocol}/{self.role}/{self.enactment}"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, TurnName) and (self.protocol, self.role, self.enactment) == (other.protocol, other.role, other.enactment)

    def __hash__(self) -> int:
        return hash((self.protocol, self.role, self.enactment))


@dataclass(frozen=True)
class Kept:
    """One event as a store keeps it: its place among all the events of
    the store, the run that it is of, when it was kept, the turn of the
    run, and the event itself, which is one of AG-UI's."""

    place: int
    run: int
    at: float
    turn: TurnName
    event: dict[str, Any]


@dataclass(frozen=True)
class Run:
    """One ask of a turn: its number, the turn, when it began and ended,
    what came of it, and its events in order.  ``ended`` and ``outcome``
    are ``None`` while the agent works."""

    run: int
    turn: TurnName
    began: float
    ended: float | None
    outcome: dict[str, Any] | None
    events: list[Kept]


class Trajectories(Protocol):
    """A store of what agents did, by turn.  Nothing is decided from it:
    it can be pruned, and it can be deleted while the deployment does not
    run (``docs/trajectory.md``)."""

    def add(self, turn: TurnName, event: Mapping[str, Any], *, at: float | None = None) -> Kept:
        """Keep *event* in the open run of *turn*.  A turn with no open
        run gets one first, which begins with ``RUN_STARTED``."""
        ...

    def finish(self, turn: TurnName, outcome: Mapping[str, Any], *, at: float | None = None) -> Kept | None:
        """End the open run of *turn* with what came of the ask:
        ``RUN_ERROR`` when *outcome* has an ``error``, and otherwise
        ``RUN_FINISHED``.  ``None``, and nothing kept, for a turn with no
        open run."""
        ...

    def cut(self, *, at: float | None = None) -> int:
        """End each open run as cut off.  How many there were."""
        ...

    def runs(self, turn: TurnName) -> list[Run]:
        """The runs of *turn*, in order, each with its events."""
        ...

    def read(self, start: int, limit: int, turn: TurnName | None = None) -> list[Kept]:
        """At most *limit* events from the place *start* on, in order; of
        *turn* alone when one is given."""
        ...

    def end(self) -> int:
        """The place after the last event that was ever kept."""
        ...

    def prune(self, before: float) -> int:
        """Remove each run that ended before the time *before*, whole.  A
        run that is open stays.  How many runs were removed."""
        ...

    def close(self) -> None: ...
