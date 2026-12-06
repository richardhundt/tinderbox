"""The policy of a dispatcher for a turn that failed.

An actor reports that its turn failed by raising an error.  The
deployment declares which classes of error are of which kind, because the
host does not know the actors:

- **transient**: another ask can succeed.  The cause is outside the turn
  and clears with time, or the turn went through a model, whose answer
  differs from one call to the next.  The dispatcher asks the turn again,
  and waits longer each time.
- **permanent**: another ask of the same kind cannot succeed until
  somebody changes something.  The dispatcher does not ask the turn again.

The dispatcher **parks** a turn that it does not ask again, and tells the
operator.  It parks a turn with a permanent failure at once, and a turn
with a transient failure when the policy gives up.

An error of neither kind is a fault of the program, and it ends the run of
the dispatcher.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class RetryPolicy:
    """Which errors of an actor count as a failed turn, and how often and
    how soon the dispatcher asks such a turn again.

    ``attempts`` is the number of times that the dispatcher asks an actor
    for one state of its record, counting the first ask.  The second ask
    comes ``delay`` seconds after the first ask failed.  Each later wait
    is ``factor`` times the wait before it, and no wait is longer than
    ``longest``.
    """

    transient: tuple[type[Exception], ...] = ()
    permanent: tuple[type[Exception], ...] = ()
    attempts: int = 5
    delay: float = 1.0
    factor: float = 2.0
    longest: float = 60.0

    def __post_init__(self) -> None:
        if self.attempts < 1:
            raise ValueError("a retry policy: an actor is asked once or more")
        if self.delay < 0 or self.factor < 1 or self.longest < self.delay:
            raise ValueError("a retry policy: the delay is 0 or more, the factor 1 or more, and the longest wait no shorter than the delay")

    @property
    def failures(self) -> tuple[type[Exception], ...]:
        """Each class that is a failed turn, of either kind."""
        return self.permanent + self.transient

    def kind(self, error: Exception) -> Literal["transient", "permanent"]:
        """The kind of *error*, which must be an instance of one of
        ``failures``.  The permanent classes are checked first, so a
        permanent class can be a subclass of a transient one."""
        return "permanent" if isinstance(error, self.permanent) else "transient"

    def wait(self, attempt: int) -> float:
        """Seconds between the failure of ask *attempt* and the next ask."""
        return min(self.longest, self.delay * self.factor ** (attempt - 1))
