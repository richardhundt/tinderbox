"""The policy of a dispatcher for a turn that failed.

A filler says that its turn failed by an error.  The deployment says which
classes of error are of which kind, because the host does not know the
fillers:

- **transient**: another ask can go well.  The cause is outside the turn
  and clears with time, or the turn went through a model, whose answer is
  not the same twice.  It is asked again, later each time.
- **permanent**: another ask of the same kind cannot go well until
  somebody changes something.  It is not asked again.

A turn that is not asked again is **parked**, and the operator is told: a
permanent failure at once, a transient one when the policy gives up.

An error of neither kind is a fault of the program, and it ends the run of
the dispatcher.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class RetryPolicy:
    """Which errors of a filler are a failed turn, and how often and how
    soon such a turn is asked again.

    ``attempts`` is how often a filler is asked for one state of its
    record, the first time counted.  The second ask comes ``delay`` seconds
    after the first failed; each later wait is ``factor`` times the one
    before, and none is longer than ``longest``.
    """

    transient: tuple[type[Exception], ...] = ()
    permanent: tuple[type[Exception], ...] = ()
    attempts: int = 5
    delay: float = 1.0
    factor: float = 2.0
    longest: float = 60.0

    def __post_init__(self) -> None:
        if self.attempts < 1:
            raise ValueError("a retry policy: a filler is asked once or more")
        if self.delay < 0 or self.factor < 1 or self.longest < self.delay:
            raise ValueError("a retry policy: the delay is 0 or more, the factor 1 or more, and the longest wait no shorter than the delay")

    @property
    def failures(self) -> tuple[type[Exception], ...]:
        """Each class that is a failed turn, of either kind."""
        return self.permanent + self.transient

    def kind(self, error: Exception) -> Literal["transient", "permanent"]:
        """The kind of *error*, which is of one of ``failures``.  The
        permanent classes are asked first, so a permanent class can be a
        subclass of a transient one."""
        return "permanent" if isinstance(error, self.permanent) else "transient"

    def wait(self, attempt: int) -> float:
        """Seconds between the failure of ask *attempt* and the next ask."""
        return min(self.longest, self.delay * self.factor ** (attempt - 1))
