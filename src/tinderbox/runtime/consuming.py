"""Operator-facing port and types for log consumers.

    with runtime.attach("bridge", bridge):
        operator = runtime.operating(scopes)
        await operator.consumers()          # progress and set-aside entries per consumer
        await operator.retry("bridge")      # retry set-aside entries
        await operator.rewind("bridge", 0)  # replay the log from an offset

A consumer reads the log by offset and maintains a derived view (for example,
the bridge projecting message facts into the knowledge base). Each consumer
persists its own cursor alongside its output. The log tracks neither consumer
offsets nor consumer groups—following Kafka's model of a manually assigned
reader seeking to a client-stored offset.

The runtime registers consumers by name solely to expose this port to
operators; it does not drive consumers itself, and the dispatcher never waits
on a consumer (`docs/contributing/decisions/0001`).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, TypedDict


class SetAsideEntry(Protocol):
    """A log entry that a consumer failed to apply: offset, exception class name, and error message."""

    @property
    def offset(self) -> int: ...
    @property
    def error(self) -> str: ...
    @property
    def why(self) -> str: ...


class ConsumerPosition(Protocol):
    """Consumer progress snapshot: next offset to apply and any earlier set-aside entries."""

    @property
    def offset(self) -> int: ...
    @property
    def set_aside(self) -> Sequence[SetAsideEntry]: ...


class Consumer(Protocol):
    """Operator-facing protocol implemented by log consumers."""

    async def position(self) -> ConsumerPosition:
        """Return the consumer's persisted progress."""
        ...

    async def retry(self) -> list[int]:
        """Retry all set-aside entries and return the offsets that succeeded."""
        ...

    async def rewind(self, offset: int = 0) -> None:
        """Rewind to `offset` and re-apply all entries from there onward.

        Raises:
            ValueError: If `offset` is out of range for the log.
        """
        ...


class UnknownConsumerError(LookupError):
    """Raised when no consumer with the requested name is attached to the runtime."""


class DuplicateConsumerError(ValueError):
    """Raised when attaching a second consumer under a name already in use."""


class SetAsideRecord(TypedDict):
    """Operator view of a single set-aside log entry."""

    offset: int
    error: str
    why: str


class ConsumerStatus(TypedDict):
    """Operator view of an attached log consumer."""

    name: str
    offset: int
    """Offset of the next log entry the consumer will apply."""
    end: int
    """Current end offset of the log; the consumer is caught up when `offset == end`."""
    set_aside: list[SetAsideRecord]


class RetryResult(TypedDict):
    """Result of retrying a consumer's set-aside entries."""

    applied: list[int]
    """Offsets of entries that succeeded on retry."""
    set_aside: list[SetAsideRecord]
    """Entries still set aside, updated with the error details from this retry."""


def format_set_aside(position: ConsumerPosition) -> list[SetAsideRecord]:
    """Convert `position.set_aside` into operator-facing `SetAsideRecord` dicts."""
    return [{"offset": one.offset, "error": one.error, "why": one.why} for one in position.set_aside]
