"""The principals of an identity in a directory, from a shell.

    python -m tinderbox.identity create who
    python -m tinderbox.identity add who alice              # prints the key, this once
    python -m tinderbox.identity rekey who alice            # prints the new key, this once
    python -m tinderbox.identity bind who alice Refund/support
    python -m tinderbox.identity unbind who alice Refund/support
    python -m tinderbox.identity remove who alice
    python -m tinderbox.identity principals who

These commands are for the operator, and they do not need a token.  A
role is plain text here, and the commands do not check that it exists.
The piece that keeps the roles checks that, when a token for the role is
used.  A deployment with a knowledge service keeps its principals in that
service's directory, and ``python -m tinderbox.service`` has the same
commands for that directory.  The commands are Typer commands.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Annotated

import typer

from tinderbox.identity.identity import Identity

PROGRAM = "python -m tinderbox.identity"
ERRORS = (OSError, LookupError, ValueError, PermissionError)
"""The errors that a command reports in one line on the standard error,
before it exits with status 1."""

app = typer.Typer(help="The principals of an identity in a directory.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Directory = Annotated[Path, typer.Argument(help="The directory of the identity.")]
Name = Annotated[str, typer.Argument(help="The name of the principal.")]
Role = Annotated[str, typer.Argument(help="The role, by the name of its protocol: Refund/support.")]


def done[T](directory: Path, action: Callable[[Identity], Awaitable[T]]) -> T:
    """Open the identity in *directory*, await *action* with it, close it,
    and return the result of *action*."""
    with Identity.open(directory) as identity:
        return asyncio.run(_awaited(action(identity)))


async def _awaited[T](given: Awaitable[T]) -> T:
    return await given


@app.command()
def create(directory: Directory) -> None:
    """Create an identity in a new directory, or in an empty one."""
    Identity.create(directory).close()


@app.command()
def add(directory: Directory, name: Name) -> None:
    """Add a principal and print its key.  The key is shown only this
    once."""
    print(done(directory, lambda identity: identity.add(name)))


@app.command()
def rekey(directory: Directory, name: Name) -> None:
    """Give a principal a new key and print the key.  The key is shown only
    this once."""
    print(done(directory, lambda identity: identity.rekey(name)))


@app.command()
def remove(directory: Directory, name: Name) -> None:
    """Remove a principal."""
    done(directory, lambda identity: identity.remove(name))


@app.command()
def bind(directory: Directory, name: Name, role: Role) -> None:
    """Allow a principal to act as a role."""
    done(directory, lambda identity: identity.bind(name, role))


@app.command()
def unbind(directory: Directory, name: Name, role: Role) -> None:
    """Remove a role from a principal."""
    done(directory, lambda identity: identity.unbind(name, role))


@app.command()
def principals(directory: Directory) -> None:
    """Print each principal and its roles."""
    for one in done(directory, lambda identity: identity.principals()):
        print(" ".join([one.name, *one.roles]))


def main(arguments: Sequence[str] | None = None) -> int:
    """Run a command and return the exit status that the shell gets.

    The status is 0 on success.  It is 1 when the command fails, and the
    error is printed in one line on the standard error.  It is 2, with
    Typer's own message, when the command line is malformed."""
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
