"""The runtime's commands: ``compile`` writes a protocol document from
its charter, and ``parked`` and ``release`` are the operator's commands
for parked turns.

    python -m tinderbox.runtime compile refund.charter
    python -m tinderbox.runtime parked desk.sqlite refund.protocol.json --state desk.state
    python -m tinderbox.runtime release desk.sqlite refund.protocol.json Refund/support '{"returnId": "R-1"}' --state desk.state

``compile`` writes the file that a deployment names under
``protocols``: the protocol of a charter as flint-lang compiles it, with
the verdict of flint-lang's verifier.  flint-lang's loader requires that
verdict.

``parked`` and ``release`` each open the log and take every role of the
protocols, as the runtime does.  With ``--state``, the deployment's state
file, a command reads the parked turns from that file, and ``release``
writes the release to it as well.  Without ``--state``, a command reads
the whole log to find the parked turns, and a deployment with a state
file then brings its state up to date when it next starts.

**Use those two only for a deployment that does not run.**  A log has one
host at a time.  A release from this command is a second writer, so a
runtime that runs on the same log stops at its next message
(``NotAlone``).  A turn that is released is asked when the deployment
next starts.  While a deployment runs, an operator releases a turn over
HTTP: ``POST /parked/release``.

The commands are built with Typer.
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

from tinderbox.host import MemoryState, NotAState, SqliteState, StateDoesNotFit, StateStore
from tinderbox.log import SqliteLog
from tinderbox.runtime.runtime import BUDGET, Runtime, document_of, protocol_of

PROGRAM = "python -m tinderbox.runtime"
ERRORS = (OSError, LookupError, ValueError, RuntimeError, StateDoesNotFit, NotAState, CharterError)
"""The errors that a command reports in one line, exiting with code 1."""

app = typer.Typer(help="A protocol document from its charter, and the parked turns of a deployment that does not run.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Log = Annotated[Path, typer.Argument(help="The SQLite file of the log.")]
Protocols = Annotated[list[Path], typer.Argument(help="The protocol documents of the deployment.")]
State = Annotated[Path | None, typer.Option(help="The state file of the deployment; without it the whole log is read.")]


@contextmanager
def runtime_of(log: Path, protocols: Sequence[Path], state: Path | None) -> Iterator[Runtime]:
    """Yield the runtime of a deployment that does not run, on the
    deployment's log, with its protocols, and with its state file when it
    has one."""
    store: StateStore = SqliteState.open(state) if state is not None else MemoryState()
    with SqliteLog.open(log) as opened, store:
        yield Runtime(opened, [protocol_of(path) for path in protocols], state=store)


@app.command(name="compile")
def compile_charter(
    charter: Annotated[Path, typer.Argument(help="The charter.")],
    protocol: Annotated[str | None, typer.Option(help="The protocol of the charter; a charter with one needs none.")] = None,
    out: Annotated[Path | None, typer.Option(help="The file to write; without it, beside the charter, as its name with .protocol.json.")] = None,
    budget: Annotated[int, typer.Option(help="How many states each search of the verifier may try.")] = BUDGET,
) -> None:
    """Compile a charter: write its protocol document, with the verifier's verdict."""
    made = document_of(charter.read_text(encoding="utf-8"), protocol, budget=budget)
    where = out if out is not None else charter.with_name(charter.stem + ".protocol.json")
    where.write_text(json.dumps(made, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {where}: {made['body']['name']}, {made['head']['hash']}")


@app.command()
def parked(log: Log, protocols: Protocols, state: State = None) -> None:
    """Print each parked turn, one JSON object on a line."""
    with runtime_of(log, protocols, state) as runtime:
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
    """Release a parked turn, to be asked when the deployment next starts."""
    with runtime_of(log, protocols, state) as runtime:
        given = json.loads(keys)
        if not isinstance(given, dict):
            raise ValueError("the keys are a JSON object")
        if not runtime.release(role, given):
            print(f"no turn of '{role}' is parked for {json.dumps(given, ensure_ascii=False)}", file=sys.stderr)
            raise typer.Exit(1)
        print(f"released {role} {json.dumps(given, ensure_ascii=False)}")


def main(arguments: Sequence[str] | None = None) -> int:
    """Run a command and return its exit code: 0 on success; 1, with the
    error in one line on standard error; or 2, with Typer's own message,
    for a command line that is wrong."""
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
