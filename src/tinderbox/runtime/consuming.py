"""A consumer of the runtime's log, as an operator sees it.

    with runtime.attach("bridge", bridge):
        operator = runtime.operating("operator")
        await operator.consumers()              # how far each has come, and what it set aside
        await operator.retry("bridge")          # try what is set aside again
        await operator.rewind("bridge", 0)      # apply the log again from an offset

A consumer reads the log by offset and builds something from it.  The
bridge, which writes the facts of each message to the knowledge base, is
a consumer.  A consumer keeps its own place, in the store where it keeps
what it builds.  The log does not know its consumers: a consumer does not
commit an offset to the log, and there are no consumer groups.  The word
is Kafka's, for a reader that is assigned the log and seeks to an offset
that it stored itself.

The runtime knows a consumer by a name and by this port, and does not
call the consumer on its own: the port is for the operator.  The dispatcher does not
wait for a consumer (``docs/contributing/decisions/0001``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, TypedDict


class Aside(Protocol):
    """An entry that a consumer could not apply: the entry's offset in the
    log, the name of the error's class, and the error's message."""

    @property
    def offset(self) -> int: ...
    @property
    def error(self) -> str: ...
    @property
    def why(self) -> str: ...


class Place(Protocol):
    """How far a consumer has come: the offset of the entry that the
    consumer applies next, and each entry before that offset that is set
    aside."""

    @property
    def offset(self) -> int: ...
    @property
    def set_aside(self) -> Sequence[Aside]: ...


class Consumer(Protocol):
    """The methods of a consumer of the log that an operator calls."""

    async def position(self) -> Place:
        """How far the consumer has come, as the consumer stores it."""
        ...

    async def retry(self) -> list[int]:
        """Try each entry that is set aside again, and return the offsets
        of the entries that are applied now."""
        ...

    async def rewind(self, offset: int = 0) -> None:
        """Go back to *offset* and apply each entry from there on again.
        An offset that the log does not have raises ``ValueError``."""
        ...


class UnknownConsumer(LookupError):
    """No consumer of that name is attached to the runtime."""


class TwoConsumers(ValueError):
    """A second consumer was attached under a name that another consumer
    has already."""


class SetAside(TypedDict):
    """An entry that is set aside, as an operator sees it."""

    offset: int
    error: str
    why: str


class Consuming(TypedDict):
    """A consumer as an operator sees it."""

    name: str
    offset: int
    """The offset of the entry that the consumer applies next."""
    end: int
    """The end of the log.  The consumer has applied every entry when its
    offset equals ``end``."""
    set_aside: list[SetAside]


class Retried(TypedDict):
    """The result of a retry."""

    applied: list[int]
    """The offsets of the entries that are applied now."""
    set_aside: list[SetAside]
    """The entries that stay set aside, each with what its error said in
    this retry."""


def set_aside(place: Place) -> list[SetAside]:
    """The entries that *place* has set aside, as an operator sees them."""
    return [{"offset": one.offset, "error": one.error, "why": one.why} for one in place.set_aside]
