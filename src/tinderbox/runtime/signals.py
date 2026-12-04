"""The events that a runtime fires (``tinderbox.kernel.Events``).

    events.on(TurnParked, tell)                 # told of each turn that is parked
    events.on(AgentEvent, recorder.heard)       # told of each thing that an agent does
    events.on(AskEnded, recorder.ended)         # told what came of each ask
    events.on(Asking, around)                   # around each ask of a filler

The first three tell, and nothing of the runtime's waits on an answer.
``Asking`` is a waterfall: a listener is around the ask of a filler, and
Tinderbox has no such listener of its own.  One that does not go on to
the filler, or that hands back another transaction, changes what the
protocol's roles do, and answers for it (``PRINCIPLES.md``, 13).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from tinderbox.host import Asked, Parked, Turn


@dataclass(frozen=True)
class TurnParked:
    """A turn was parked: nobody asks it again until somebody acts.  It is
    fired when the turn is parked, and again when a run begins on a log
    in which the turn is parked.  Fired with ``parallel``; what a listener
    raises ends the run."""

    parked: Parked


@dataclass(frozen=True)
class AgentEvent:
    """Something that an agent did in a turn: *event* is one of AG-UI's
    events, as JSON.  Fired with ``parallel``; what a listener raises is
    written to the log of the program and fails no turn."""

    turn: Turn
    event: Mapping[str, Any]


@dataclass(frozen=True)
class AskEnded:
    """What came of an ask, of an agent or of any other filler.  Fired
    with ``parallel``; what a listener raises is written to the log of the
    program."""

    asked: Asked


@dataclass(frozen=True)
class Asking:
    """A filler is about to be asked for *turn*, as the role *role* by
    the name of its protocol.  Fired as a waterfall around the ask:
    ``next`` gives what the filler returns, a transaction or ``None``."""

    role: str
    turn: Turn
