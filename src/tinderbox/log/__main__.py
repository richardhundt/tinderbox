"""Command-line interface for ``tinderbox.log`` using newline-delimited JSON.

Usage::

    python -m tinderbox.log create log.sqlite
    echo '{"a": 1}' | python -m tinderbox.log append log.sqlite    # prints 0
    python -m tinderbox.log read log.sqlite --from 0
    python -m tinderbox.log follow log.sqlite --from 0 --timeout 5

Only this CLI module imports Typer; the core ``tinderbox.log`` package imports
only the standard library.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Annotated

import typer

from tinderbox.log.port import Entry, follow as following
from tinderbox.log.sqlite import InvalidLogError, SqliteLog

PROGRAM = "python -m tinderbox.log"
ERRORS = (FileExistsError, FileNotFoundError, InvalidLogError, ValueError)
"""Exception types reported as a single-line message on stderr with exit code 1."""

app = typer.Typer(help="A durable list of JSON values.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Where = Annotated[Path, typer.Argument(help="The SQLite file of the log.")]
From = Annotated[int, typer.Option("--from", help="The offset of the first entry to print.")]


def _print(entries: Iterable[Entry]) -> None:
    for entry in entries:
        print(json.dumps(entry.as_json(), ensure_ascii=False, separators=(",", ":")), flush=True)


def _iter_entries(log: SqliteLog, start: int, limit: int | None) -> Iterable[Entry]:
    """Yield up to *limit* entries starting at *start*, or all existing entries if *limit* is ``None``."""
    left = log.end() - start if limit is None else limit
    while left > 0:
        entries = log.read(start, min(left, 100))
        if not entries:
            return
        yield from entries
        start = entries[-1].offset + 1
        left -= len(entries)


@app.command()
def create(path: Where) -> None:
    """Create a new empty log file."""
    SqliteLog.create(path).close()


@app.command()
def append(path: Where) -> None:
    """Append each non-blank JSON line from stdin and print its offset."""
    with SqliteLog.open(path) as log:
        for number, line in enumerate(sys.stdin, start=1):
            if line.strip() == "":
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"line {number} is not JSON: {error}") from error
            print(log.append(value), flush=True)


@app.command()
def end(path: Where) -> None:
    """Print the next offset to be assigned."""
    with SqliteLog.open(path) as log:
        print(log.end())


@app.command()
def read(path: Where, start: From = 0, limit: Annotated[int | None, typer.Option(help="At most this many; every entry when left out.")] = None) -> None:
    """Print entries starting from an offset."""
    with SqliteLog.open(path) as log:
        _print(_iter_entries(log, start, limit))


@app.command()
def follow(path: Where, start: From = 0, timeout: Annotated[float | None, typer.Option(help="End after this many seconds with no entry.")] = None) -> None:
    """Print entries from an offset and stream newly appended entries."""
    with SqliteLog.open(path) as log:
        _print(following(log, start, timeout=timeout))


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the CLI with *arguments* and return a shell exit code.

    Returns:
        ``0`` on success, ``1`` on handled command errors (printed as a single
        line to stderr), or ``2`` on malformed arguments (with Typer's usage error).
    """
    try:
        app(args=None if arguments is None else list(arguments), prog_name=PROGRAM)
    except SystemExit as ended:
        return ended.code if isinstance(ended.code, int) else int(ended.code is not None)
    except ERRORS as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
