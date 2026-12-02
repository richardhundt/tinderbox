"""The log from a shell: one JSON value on each line, in and out."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Sequence

from tinderbox.log.port import Entry, follow
from tinderbox.log.sqlite import NotALog, SqliteLog


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tinderbox.log", description="A durable list of JSON values.")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create", help="make a new, empty log")
    create.add_argument("path")

    append = commands.add_parser("append", help="add each line of the input as an entry; print its offset")
    append.add_argument("path")

    end = commands.add_parser("end", help="print the offset that the next entry gets")
    end.add_argument("path")

    read = commands.add_parser("read", help="print the entries from an offset")
    read.add_argument("path")
    read.add_argument("--from", dest="start", type=int, default=0)
    read.add_argument("--limit", type=int, default=None, help="at most this many; every entry when left out")

    following = commands.add_parser("follow", help="print the entries from an offset, with what is added later")
    following.add_argument("path")
    following.add_argument("--from", dest="start", type=int, default=0)
    following.add_argument("--timeout", type=float, default=None, help="end after this many seconds with no entry")

    return parser


def _print(entries: Iterable[Entry]) -> None:
    for entry in entries:
        print(json.dumps(entry.as_json(), ensure_ascii=False, separators=(",", ":")), flush=True)


def _to_the_end(log: SqliteLog, start: int, limit: int | None) -> Iterable[Entry]:
    """The entries from *start*: *limit* of them, or each one that the log
    has now."""
    left = log.end() - start if limit is None else limit
    while left > 0:
        entries = log.read(start, min(left, 100))
        if not entries:
            return
        yield from entries
        start = entries[-1].offset + 1
        left -= len(entries)


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    try:
        if options.command == "create":
            SqliteLog.create(options.path).close()
            return 0
        with SqliteLog.open(options.path) as log:
            if options.command == "append":
                for number, line in enumerate(sys.stdin, start=1):
                    if line.strip() == "":
                        continue
                    try:
                        value = json.loads(line)
                    except json.JSONDecodeError as error:
                        raise ValueError(f"line {number} is not JSON: {error}") from error
                    print(log.append(value), flush=True)
            elif options.command == "end":
                print(log.end())
            elif options.command == "read":
                _print(_to_the_end(log, options.start, options.limit))
            else:
                _print(follow(log, options.start, timeout=options.timeout))
    except (FileExistsError, FileNotFoundError, NotALog, ValueError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
