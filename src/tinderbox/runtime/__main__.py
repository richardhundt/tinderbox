"""CLI commands for compiling charters and managing parked turns offline.

    python -m tinderbox.runtime compile refund.charter
    python -m tinderbox.runtime parked desk.sqlite refund.protocol.json --state desk.state
    python -m tinderbox.runtime release desk.sqlite refund.protocol.json Refund/support '{"returnId": "R-1"}' --state desk.state

`compile` compiles a flint-lang charter into the JSON protocol document
referenced under `protocols` in a deployment config, embedding the flint-lang
verifier verdict required by flint-lang's loader.

`parked` and `release` open the log and register every role of the given
protocols, mirroring the runtime. If `--state` is provided, parked turns are
read from the state file and `release` updates it in place. Without `--state`,
the entire log is scanned, and a deployment with a state file catches up on
next startup.

**Use `parked` and `release` only against a stopped deployment.** A log allows
only one active host writer at a time; releasing a turn from the CLI while a
runtime is running introduces a second writer and causes the running runtime to
stop on its next message (`ConcurrentWriterError`). Released turns are dispatched when the
deployment next starts. For a running deployment, use `POST /parked/release`.

Built with Typer.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer
from flint.ail import CharterError

from tinderbox.host import InvalidStateFileError, MemoryState, SqliteState, StateMismatchError, StateStore
from tinderbox.log import SqliteLog
from tinderbox.runtime.runtime import BUDGET, Runtime, compile_protocol, load_protocol

PROGRAM = "python -m tinderbox.runtime"
ERRORS = (OSError, LookupError, ValueError, RuntimeError, StateMismatchError, InvalidStateFileError, CharterError)
"""Exceptions reported as a single line on stderr with exit code 1."""

app = typer.Typer(help="A protocol document from its charter, and the parked turns of a deployment that does not run.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Log = Annotated[Path, typer.Argument(help="The SQLite file of the log.")]
Protocols = Annotated[list[Path], typer.Argument(help="The protocol documents of the deployment.")]
State = Annotated[Path | None, typer.Option(help="The state file of the deployment; without it the whole log is read.")]


@contextmanager
def open_runtime(log: Path, protocols: Sequence[Path], state: Path | None) -> Iterator[Runtime]:
    """Yield a `Runtime` for a stopped deployment from its log, protocols, and optional state file."""
    store: StateStore = SqliteState.open(state) if state is not None else MemoryState()
    with SqliteLog.open(log) as opened, store:
        yield Runtime(opened, [load_protocol(path) for path in protocols], state=store)


@app.command(name="compile")
def compile_charter(
    charter: Annotated[Path, typer.Argument(help="The charter.")],
    protocol: Annotated[str | None, typer.Option(help="The protocol of the charter; a charter with one needs none.")] = None,
    out: Annotated[Path | None, typer.Option(help="The file to write; without it, beside the charter, as its name with .protocol.json.")] = None,
    budget: Annotated[int, typer.Option(help="How many states each search of the verifier may try.")] = BUDGET,
) -> None:
    """Compile a charter into a verified protocol JSON document."""
    made = compile_protocol(charter.read_text(encoding="utf-8"), protocol, budget=budget)
    where = out if out is not None else charter.with_name(charter.stem + ".protocol.json")
    where.write_text(json.dumps(made, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {where}: {made['body']['name']}, {made['head']['hash']}")
    verdicts = made["head"].get("verdicts") or []
    completes = verdicts[-1]["completes"]["verdict"] if verdicts else None
    if completes is not None and completes != "proved":
        print(f"warning: completion verdict is '{completes}'", file=sys.stderr)


@app.command()
def parked(log: Log, protocols: Protocols, state: State = None) -> None:
    """Print each parked turn as one JSON object per line."""
    with open_runtime(log, protocols, state) as runtime:
        for turn in runtime.parked():
            print(json.dumps({**turn, "role": runtime.name(turn["protocol"], turn["role"])}, ensure_ascii=False))


@app.command()
def release(
    log: Log,
    protocols: Protocols,
    role: Annotated[str, typer.Argument(help="The role, by the name of its protocol: Refund/support.")],
    keys: Annotated[str, typer.Argument(help="The enactment, as a JSON object of its entry keys.")],
    state: State = None,
) -> None:
    """Release a parked turn so it is dispatched when the deployment next starts."""
    with open_runtime(log, protocols, state) as runtime:
        given = json.loads(keys)
        if not isinstance(given, dict):
            raise ValueError("the keys are a JSON object")
        if not runtime.release(role, given):
            print(f"no turn of '{role}' is parked for {json.dumps(given, ensure_ascii=False)}", file=sys.stderr)
            raise typer.Exit(1)
        print(f"released {role} {json.dumps(given, ensure_ascii=False)}")


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the CLI and return its exit code.

    Returns:
        0 on success, 1 on a handled error (logged as one line to stderr), or 2
        on invalid CLI arguments (handled by Typer).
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
