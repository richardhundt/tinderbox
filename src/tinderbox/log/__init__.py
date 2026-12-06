"""The log: a durable list of JSON values.

A new entry is added at the end and gets the next offset: 0 for the first
entry, and one more for each entry after it.  An entry never changes and is
never removed.  A log does not interpret its entries.  The meaning of an
entry is a matter for its writer and its readers.

    log = SqliteLog.create("log.sqlite")
    offset = log.append({"outcome": "accepted"})      # 0
    log.read(0, 100)                                  # [Entry(0, {...})]
    log.end()                                         # 1
    for entry in follow(log, 0, timeout=5.0): ...     # with what is added later

The port is ``Log``: ``append``, ``read``, ``end`` and ``wait``.  ``follow``
is written once, over the port, and so works with every log.  ``SqliteLog``
is the first log.  ``docs/log.md`` states the rules that each log must keep,
and ``tests/log/log_rules.py`` tests a log against them.

The same from a shell, one JSON value on each line:

    python -m tinderbox.log create log.sqlite
    echo '{"a": 1}' | python -m tinderbox.log append log.sqlite    # prints 0
    python -m tinderbox.log read log.sqlite --from 0
    python -m tinderbox.log follow log.sqlite --from 0 --timeout 5

This piece imports only the standard library.
"""

from tinderbox.log.port import Entry, Log, follow
from tinderbox.log.sqlite import NotALog, SqliteLog

__all__ = ["Entry", "Log", "NotALog", "SqliteLog", "follow"]
