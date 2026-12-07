"""CLI for managing grants in a standalone directory-backed gate.

    python -m tinderbox.gate create scopes
    python -m tinderbox.gate load scopes refund.protocol.json       # register protocol roles
    python -m tinderbox.gate grant scopes operator runtime.parked:read
    python -m tinderbox.gate revoke scopes operator runtime.parked:read
    python -m tinderbox.gate grants scopes

These Typer commands are for local operators and require no token. They target
deployments without a knowledge service, where the gate directory is configured
on the `gate` plugin. Deployments with a knowledge service store grants in the
service directory and use `python -m tinderbox.service`, which also knows
ontology entity types; this CLI only handles owned nouns (e.g.
`runtime.parked`) and cannot grant entity types.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Annotated

import charter.document
import typer

from tinderbox.gate.gate import Gate

PROGRAM = "python -m tinderbox.gate"
ERRORS = (OSError, LookupError, ValueError, PermissionError)
"""Exception types formatted as single-line stderr messages with exit code 1."""

app = typer.Typer(help="The grants of a gate in a directory.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Directory = Annotated[Path, typer.Argument(help="The directory of the gate.")]
Role = Annotated[str, typer.Argument(help="The role: one of a protocol by the name of its protocol, Refund/support, or a name of the deployment's own, operator.")]
AScope = Annotated[str, typer.Argument(help="The scope, noun:verb: runtime.parked:read.")]


def _run_with_gate[T](directory: Path, action: Callable[[Gate], Awaitable[T]]) -> T:
    """Open the gate in `directory`, await `action` against it, and close it."""
    with Gate.open(directory) as gate:
        return asyncio.run(_resolve(action(gate)))


async def _resolve[T](result: Awaitable[T]) -> T:
    return await result


@app.command()
def create(directory: Directory) -> None:
    """Create a gate in a new or empty directory."""
    Gate.create(directory).close()


@app.command()
def load(directory: Directory, document: Annotated[Path, typer.Argument(help="The protocol document.")]) -> None:
    """Register a protocol's roles so they can hold grants."""
    protocol = charter.document.load(json.loads(document.read_text(encoding="utf-8")))
    _run_with_gate(directory, lambda gate: gate.load(protocol))
    print(protocol.name)


@app.command()
def grant(directory: Directory, role: Role, scope: AScope) -> None:
    """Grant a scope to a role."""
    _run_with_gate(directory, lambda gate: gate.grant(role, scope))


@app.command()
def revoke(directory: Directory, role: Role, scope: AScope) -> None:
    """Revoke a scope from a role."""
    _run_with_gate(directory, lambda gate: gate.revoke(role, scope))


@app.command()
def grants(directory: Directory) -> None:
    """List all roles with grants and their scopes."""
    for role, scopes in _run_with_gate(directory, lambda gate: gate.grants()).items():
        print(" ".join([role, *(str(scope) for scope in scopes)]))


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the CLI and return the process exit code.

    Returns:
        0 on success, 1 on expected operational errors (printed as a single
        line to stderr), or 2 on invalid CLI arguments (handled by Typer).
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
