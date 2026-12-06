"""Log storage port, entry record, validation helpers, and generic ``follow`` iterator.

Contract rules for ``Log`` implementations are specified in ``docs/log.md``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Entry:
    """A single log entry pairing an offset with its JSON value.

    Attributes:
        offset: 0-based position of the entry in the log.
        value: Decoded JSON payload.
    """

    offset: int
    value: Any

    def as_json(self) -> dict[str, Any]:
        """Return the entry as a dict with ``offset`` and ``entry`` keys for JSON line output."""
        return {"offset": self.offset, "entry": self.value}


class Log(Protocol):
    """Storage protocol for a durable, append-only log of JSON values.

    Entries are appended sequentially at the end and are never modified or deleted.
    """

    def append(self, value: Any) -> int:
        """Append *value* at the end of the log and return its offset.

        When this returns, the entry is durable and visible to all readers
        (LOG-1 to LOG-4).
        """
        ...

    def read(self, start: int, limit: int) -> list[Entry]:
        """Return up to *limit* entries starting at *start*, in offset order.

        Returns an empty list if *start* is at or past the end of the log (LOG-5).
        """
        ...

    def end(self) -> int:
        """Return the next offset to be assigned, equal to the total entry count (LOG-6)."""
        ...

    def wait(self, offset: int, timeout: float) -> bool:
        """Block until an entry exists at *offset* or *timeout* seconds elapse (LOG-7).

        Returns:
            ``True`` as soon as an entry is available at *offset*, or ``False``
            if the timeout expires first.
        """
        ...


def serialize_entry(value: Any) -> str:
    """Serialize *value* to a compact UTF-8 JSON string (LOG-1).

    Raises:
        ValueError: If *value* is not JSON-serializable or does not compare
            equal after round-tripping through ``json.loads`` (for example,
            tuples or dicts with non-string keys).
    """
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        text.encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ValueError(f"an entry is a JSON value: {error}") from error
    if json.loads(text) != value:
        raise ValueError(
            "an entry is a JSON value: this one is not equal to its JSON text read back "
            "(a tuple, or the name of a member that is not a string)"
        )
    return text


def validate_int(name: str, value: object, minimum: int) -> int:
    """Validate that *value* is a non-boolean integer >= *minimum* and return it.

    Raises:
        ValueError: If *value* is a ``bool``, not an ``int``, or less than *minimum*.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name}: a whole number of {minimum} or more is expected, not {value!r}")
    return value


def follow(log: Log, start: int = 0, *, timeout: float | None = None, batch: int = 100) -> Iterator[Entry]:
    """Yield entries from *log* starting at *start*, then stream newly appended entries (LOG-8).

    Yields each entry once in offset order, including entries appended later by
    this process or another. Stops if no new entry arrives for *timeout*
    seconds; if *timeout* is ``None``, runs indefinitely.
    """
    offset = validate_int("start", start, 0)
    validate_int("batch", batch, 1)
    while True:
        entries = log.read(offset, batch)
        if entries:
            yield from entries
            offset = entries[-1].offset + 1
        elif timeout is None:
            log.wait(offset, 1.0)
        elif not log.wait(offset, timeout):
            return
