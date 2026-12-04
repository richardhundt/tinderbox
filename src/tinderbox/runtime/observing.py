"""Who is told what the agents of a runtime do."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from tinderbox.host import Asked, Turn


class Observer(Protocol):
    """Who is told what the agents of a runtime do, and what came of each
    ask (``Runtime.observe``).  The recorder of trajectories is one.
    Nothing is asked of an observer and nothing is decided from what it
    is told: one that fails fails no turn."""

    def event(self, turn: Turn, event: Mapping[str, Any]) -> None:
        """Something that an agent did in *turn*: one event of AG-UI, as
        JSON."""
        ...

    def ended(self, asked: Asked) -> None:
        """What came of an ask, of an agent or of any other filler."""
        ...
