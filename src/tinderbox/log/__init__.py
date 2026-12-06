"""Append-only durable log of JSON values.

Entries are appended with sequential 0-based offsets and are immutable: once
written, an entry is never modified or deleted. The log treats entry payloads
as opaque JSON values; interpretation belongs to writers and readers.

Example::

    log = SqliteLog.create("log.sqlite")
    offset = log.append({"outcome": "accepted"})      # 0
    log.read(0, 100)                                  # [Entry(0, {...})]
    log.end()                                         # 1
    for entry in follow(log, 0, timeout=5.0): ...     # includes future appends

From the shell (newline-delimited JSON)::

    python -m tinderbox.log create log.sqlite
    echo '{"a": 1}' | python -m tinderbox.log append log.sqlite    # prints 0
    python -m tinderbox.log read log.sqlite --from 0
    python -m tinderbox.log follow log.sqlite --from 0 --timeout 5

The storage port is ``Log`` (``append``, ``read``, ``end``, ``wait``).
``follow`` is implemented against the port and works with any backend;
``SqliteLog`` is the built-in SQLite implementation. Contract rules are
specified in ``docs/log.md`` and verified by ``tests/log/log_rules.py``.

Layer: component. Imports only the standard library (except the CLI entrypoint
``tinderbox.log.__main__``, which imports Typer).
"""

from tinderbox.log.port import Entry, Log, follow
from tinderbox.log.sqlite import InvalidLogError, SqliteLog

__all__ = ["Entry", "InvalidLogError", "Log", "SqliteLog", "follow"]
