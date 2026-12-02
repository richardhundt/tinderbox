"""The port of a log: what every log does, whatever keeps it (the rules
are in ``docs/log.md``)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Entry:
    """One entry of a log: a JSON value, and the offset it is at."""

    offset: int
    value: Any

    def as_json(self) -> dict[str, Any]:
        """The entry as one JSON object, for a line of text."""
        return {"offset": self.offset, "entry": self.value}


class Log(Protocol):
    """A durable list of JSON values.  An entry is added at the end, and it
    never changes and is never removed."""

    def append(self, value: Any) -> int:
        """Add *value* at the end and return its offset.  When this returns,
        the entry is durable and every reader has it (LOG-1 to LOG-4)."""
        ...

    def read(self, start: int, limit: int) -> list[Entry]:
        """The entries from the offset *start*, in order, *limit* of them at
        most; none when *start* is the end or past it (LOG-5)."""
        ...

    def end(self) -> int:
        """The offset that the next entry gets, which is the count of the
        entries (LOG-6)."""
        ...

    def wait(self, offset: int, timeout: float) -> bool:
        """``True`` as soon as the log has an entry at *offset*; ``False``
        when it has none after *timeout* seconds (LOG-7)."""
        ...


def text_of(value: Any) -> str:
    """The JSON text that a log keeps for *value*.  A value that is not a
    JSON value is a ``ValueError``: the text, read back, must be equal to
    it (LOG-1)."""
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


def whole(name: str, value: object, least: int) -> int:
    """*value*, having checked that it is a whole number of *least* or
    more."""
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        raise ValueError(f"{name}: a whole number of {least} or more is expected, not {value!r}")
    return value


def follow(log: Log, start: int = 0, *, timeout: float | None = None, batch: int = 100) -> Iterator[Entry]:
    """Each entry of *log* from the offset *start*, once and in order, with
    the entries that are added later, by this process or another (LOG-8).
    It ends when no entry comes for *timeout* seconds; with no timeout it
    does not end."""
    offset = whole("start", start, 0)
    whole("batch", batch, 1)
    while True:
        entries = log.read(offset, batch)
        if entries:
            yield from entries
            offset = entries[-1].offset + 1
        elif timeout is None:
            log.wait(offset, 1.0)
        elif not log.wait(offset, timeout):
            return
