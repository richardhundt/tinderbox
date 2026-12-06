"""Retry and parking policy for failed actor turns.

Actors signal a turn failure by raising an exception. Because the host is
agnostic to actor implementations, the deployment classifies exception types:

- **transient**: Retryable (external/temporary fault or non-deterministic model
  output). Retried with exponential backoff.
- **permanent**: Non-retryable without external intervention. Parked immediately.

The dispatcher **parks** a turn—persisting it in the log and escalating to the
operator—immediately on a permanent failure, or once transient retries are
exhausted.

Exceptions matching neither class are treated as actor program faults and abort
the dispatcher run (unless handled by a ``Fault`` callback).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


class TransientError(Exception):
    """Base class for retryable turn failures.

    Any exception inheriting from ``TransientError`` is automatically classified
    as transient by every ``RetryPolicy``—even when raised from a downstream
    actor or ``Dispatching`` listener without customizing ``ProtocolRuntime``.
    """


class PermanentError(Exception):
    """Base class for non-retryable turn failures.

    Any exception inheriting from ``PermanentError`` is automatically classified
    as permanent by every ``RetryPolicy`` and parks the turn immediately.
    """


@dataclass(frozen=True)
class RetryPolicy:
    """Configuration classifying actor exceptions and controlling exponential retry backoff.

    Attributes:
        transient: Exception classes eligible for retry.
        permanent: Exception classes that park the turn immediately.
        attempts: Total attempts for a given record state, including the initial
            invocation (must be >= 1).
        delay: Base backoff delay in seconds before the second attempt (>= 0).
        factor: Multiplier applied to the backoff after each subsequent failure (>= 1).
        max_delay: Upper bound on retry backoff in seconds (>= ``delay``).
    """

    transient: tuple[type[Exception], ...] = ()
    permanent: tuple[type[Exception], ...] = ()
    attempts: int = 5
    delay: float = 1.0
    factor: float = 2.0
    max_delay: float = 60.0

    def __post_init__(self) -> None:
        if self.attempts < 1:
            raise ValueError("a retry policy: an actor is asked once or more")
        if self.delay < 0 or self.factor < 1 or self.max_delay < self.delay:
            raise ValueError("a retry policy: the delay is 0 or more, the factor 1 or more, and max_delay no shorter than the delay")

    @property
    def failures(self) -> tuple[type[Exception], ...]:
        """All classified failure exception classes (``permanent`` first, then ``transient``)."""
        return self.permanent + (PermanentError,) + self.transient + (TransientError,)

    def kind(self, error: Exception) -> Literal["transient", "permanent"]:
        """Classify *error* as ``"permanent"`` or ``"transient"``.

        *error* must be an instance of ``self.failures``. Checks ``permanent``
        (and ``PermanentError``) before ``transient`` (and ``TransientError``)
        so a permanent exception may subclass a transient one.
        """
        return "permanent" if isinstance(error, self.permanent + (PermanentError,)) else "transient"

    def wait(self, attempt: int) -> float:
        """Return backoff seconds before the retry following failed attempt *attempt*."""
        return min(self.max_delay, self.delay * self.factor ** (attempt - 1))
