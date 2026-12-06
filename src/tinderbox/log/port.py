"""The port of a log: the functions that every log provides, whatever
stores it.  The rules are in ``docs/log.md``."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Entry:
    """One entry of a log: a JSON value and its offset."""

    offset: int
    value: Any

    def as_json(self) -> dict[str, Any]:
        """Return the entry as one JSON object with the keys ``offset``
        and ``entry``, to print as a line of text."""
        return {"offset": self.offset, "entry": self.value}


class Log(Protocol):
    """A durable list of JSON values.  A new entry is added at the end.  An
    entry never changes and is never removed."""

    def append(self, value: Any) -> int:
        """Add *value* at the end and return its offset.  When this returns,
        the entry is durable and every reader can read it (LOG-1 to LOG-4)."""
        ...

    def read(self, start: int, limit: int) -> list[Entry]:
        """Return the entries from the offset *start*, in order, at most
        *limit* of them.  Return an empty list when *start* is the end or
        past it (LOG-5)."""
        ...

    def end(self) -> int:
        """Return the offset that the next entry gets, which is the count of
        the entries (LOG-6)."""
        ...

    def wait(self, offset: int, timeout: float) -> bool:
        """Return ``True`` as soon as the log has an entry at *offset*.
        Return ``False`` when the log still does not have one after
        *timeout* seconds (LOG-7)."""
        ...


def text_of(value: Any) -> str:
    """Return the JSON text that a log stores for *value*.  Raise
    ``ValueError`` when *value* is not a JSON value.  The test is that the
    text, parsed back, must be equal to *value* (LOG-1)."""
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
    """Return *value* after checking that it is an integer and at least
    *least*.  Raise ``ValueError`` when it is not."""
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        raise ValueError(f"{name}: a whole number of {least} or more is expected, not {value!r}")
    return value


def follow(log: Log, start: int = 0, *, timeout: float | None = None, batch: int = 100) -> Iterator[Entry]:
    """Yield each entry of *log* from the offset *start*, once and in
    order, and then each entry that is added later, by this process or by
    another (LOG-8).  The iterator ends when no entry arrives for *timeout*
    seconds.  When *timeout* is ``None``, the iterator does not end."""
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
