"""A consumer of the runtime's log, as an operator sees it.

    with runtime.attach("bridge", bridge):
        operator = runtime.operating("operator")
        await operator.consumers()              # how far each has come, and what it set aside
        await operator.retry("bridge")          # try what is set aside again
        await operator.rewind("bridge", 0)      # apply the log again from an offset

A consumer reads the log by offset and makes something of it; the bridge,
which writes the facts of each message to the knowledge base, is one.  It
keeps its own place, where it keeps what it makes.  The log knows nothing
of its consumers, and there is no commit to it and no group: the name is
Kafka's for a reader that is assigned the log and seeks to an offset that
it stored itself.

The runtime knows a consumer by this port and by a name, and asks nothing
of it by itself: the port is for the operator.  The dispatcher does not
wait for a consumer (``docs/contributing/decisions/0001``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, TypedDict


class Aside(Protocol):
    """An entry that a consumer could not apply: where it is in the log,
    the name of the class of the error, and what the error said."""

    @property
    def offset(self) -> int: ...
    @property
    def error(self) -> str: ...
    @property
    def why(self) -> str: ...


class Place(Protocol):
    """How far a consumer has come: the offset of the entry that it
    applies next, and each entry before it that is set aside."""

    @property
    def offset(self) -> int: ...
    @property
    def set_aside(self) -> Sequence[Aside]: ...


class Consumer(Protocol):
    """What an operator asks of a consumer of the log."""

    async def position(self) -> Place:
        """How far it has come, as it keeps it."""
        ...

    async def retry(self) -> list[int]:
        """Try each entry that is set aside again.  The offsets of the
        ones that are applied now."""
        ...

    async def rewind(self, offset: int = 0) -> None:
        """Go back to *offset*: each entry from there on is applied
        again.  An offset that the log does not have is a
        ``ValueError``."""
        ...


class UnknownConsumer(LookupError):
    """No consumer of that name is attached to the runtime."""


class TwoConsumers(ValueError):
    """A second consumer was attached by a name that one has."""


class SetAside(TypedDict):
    """An entry that is set aside, as an operator is shown it."""

    offset: int
    error: str
    why: str


class Consuming(TypedDict):
    """A consumer as an operator is shown it."""

    name: str
    offset: int
    """The offset of the entry that it applies next."""
    end: int
    """The end of the log: the consumer has applied everything when its
    offset is this."""
    set_aside: list[SetAside]


class Retried(TypedDict):
    """What a retry did."""

    applied: list[int]
    """The offsets of the entries that are applied now."""
    set_aside: list[SetAside]
    """What stays set aside, with what was said this time."""


def set_aside(place: Place) -> list[SetAside]:
    """What *place* has as set aside, as an operator is shown it."""
    return [{"offset": one.offset, "error": one.error, "why": one.why} for one in place.set_aside]
