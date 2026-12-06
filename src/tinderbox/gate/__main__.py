"""Manage the grants of a gate in a directory, from a shell.

    python -m tinderbox.gate create scopes
    python -m tinderbox.gate load scopes refund.protocol.json       # the roles of a protocol can then hold grants
    python -m tinderbox.gate grant scopes operator runtime.parked:read
    python -m tinderbox.gate revoke scopes operator runtime.parked:read
    python -m tinderbox.gate grants scopes

The commands are for the operator, and they do not ask for a token.  They
are for a deployment without a knowledge service, which names the gate's
directory in the entry of the plugin ``gate``.  A deployment with a
knowledge service keeps its grants in that service's directory, and
``python -m tinderbox.service`` has the same commands for it, which also
know the entity types.  Here a scope names an owned noun, such as
``runtime.parked``, and cannot name an entity type.  The commands are
Typer commands.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Annotated

import flint.document
import typer

from tinderbox.gate.gate import Gate

PROGRAM = "python -m tinderbox.gate"
ERRORS = (OSError, LookupError, ValueError, PermissionError)
"""The errors that a command reports in one line, exiting with code 1."""

app = typer.Typer(help="The grants of a gate in a directory.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Directory = Annotated[Path, typer.Argument(help="The directory of the gate.")]
Role = Annotated[str, typer.Argument(help="The role: one of a protocol by the name of its protocol, Refund/support, or a name of the deployment's own, operator.")]
AScope = Annotated[str, typer.Argument(help="The scope, noun:verb: runtime.parked:read.")]


def done[T](directory: Path, action: Callable[[Gate], Awaitable[T]]) -> T:
    """Open the gate of *directory*, do *action* with it, and close it."""
    with Gate.open(directory) as gate:
        return asyncio.run(_awaited(action(gate)))


async def _awaited[T](given: Awaitable[T]) -> T:
    return await given


@app.command()
def create(directory: Directory) -> None:
    """Create a gate in a directory that does not exist or is empty."""
    Gate.create(directory).close()


@app.command()
def load(directory: Directory, document: Annotated[Path, typer.Argument(help="The protocol document.")]) -> None:
    """Keep the roles of a protocol, so that they can hold grants."""
    protocol = flint.document.load(json.loads(document.read_text(encoding="utf-8")))
    done(directory, lambda gate: gate.load(protocol))
    print(protocol.name)


@app.command()
def grant(directory: Directory, role: Role, scope: AScope) -> None:
    """Give a role a scope."""
    done(directory, lambda gate: gate.grant(role, scope))


@app.command()
def revoke(directory: Directory, role: Role, scope: AScope) -> None:
    """Take a scope from a role."""
    done(directory, lambda gate: gate.revoke(role, scope))


@app.command()
def grants(directory: Directory) -> None:
    """Print each role that has a grant, and its scopes."""
    for role, scopes in done(directory, lambda gate: gate.grants()).items():
        print(" ".join([role, *(str(scope) for scope in scopes)]))


def main(arguments: Sequence[str] | None = None) -> int:
    """Run a command and return its exit code: 0 on success; 1, with the
    error in one line on standard error; or 2, with Typer's own message,
    for a command line that is not valid."""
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
