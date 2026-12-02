"""The log: a durable list of JSON values.

An entry is added at the end and gets an offset: 0 for the first, and one
more for each next.  An entry never changes and is never removed.  A log
does not read its entries: what an entry means is its writer's and its
readers'.

    log = SqliteLog.create("log.sqlite")
    offset = log.append({"outcome": "accepted"})      # 0
    log.read(0, 100)                                  # [Entry(0, {...})]
    log.end()                                         # 1
    for entry in follow(log, 0, timeout=5.0): ...     # with what is added later

The port is ``Log``: ``append``, ``read``, ``end`` and ``wait``.  ``follow``
is written once, over the port.  ``SqliteLog`` is the first log; the rules
that each log keeps are in ``docs/log.md``, and ``tests/log/log_rules.py``
holds a log to them.

The same from a shell, one JSON value on each line:

    python -m tinderbox.log create log.sqlite
    echo '{"a": 1}' | python -m tinderbox.log append log.sqlite    # prints 0
    python -m tinderbox.log read log.sqlite --from 0
    python -m tinderbox.log follow log.sqlite --from 0 --timeout 5

This piece imports nothing but the standard library.
"""

from tinderbox.log.port import Entry, Log, follow
from tinderbox.log.sqlite import NotALog, SqliteLog

__all__ = ["Entry", "Log", "NotALog", "SqliteLog", "follow"]
