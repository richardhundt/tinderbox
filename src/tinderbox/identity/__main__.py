"""CLI for managing principals in a standalone directory-backed identity.

    python -m tinderbox.identity create who
    python -m tinderbox.identity add who alice              # prints the key once
    python -m tinderbox.identity rekey who alice            # prints the new key once
    python -m tinderbox.identity bind who alice Refund/support
    python -m tinderbox.identity unbind who alice Refund/support
    python -m tinderbox.identity remove who alice
    python -m tinderbox.identity principals who

These Typer commands are for local operators and require no token. Role names
are stored as opaque strings without verifying that they exist; the gate layer
validates role existence when a token is presented. Deployments with a
knowledge service store principals in the service directory and use
`python -m tinderbox.service`.
"""

from __future__ import annotations

import asyncio
import getpass
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Annotated

import typer

from tinderbox.identity.identity import Identity

PROGRAM = "python -m tinderbox.identity"
ERRORS = (OSError, LookupError, ValueError, PermissionError)
"""Exception types formatted as single-line stderr messages with exit code 1."""

app = typer.Typer(help="The principals of an identity in a directory.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Directory = Annotated[Path, typer.Argument(help="The directory of the identity.")]
Name = Annotated[str, typer.Argument(help="The name of the principal.")]
Role = Annotated[str, typer.Argument(help="The role, by the name of its protocol: Refund/support.")]
PasswordOpt = Annotated[bool, typer.Option("--password", help="Prompt interactively for a chosen password instead of generating a random key.")]
PasswordStdinOpt = Annotated[bool, typer.Option("--password-stdin", help="Read a chosen password from standard input instead of generating a random key.")]


def _read_chosen_key(password: bool, password_stdin: bool) -> str | None:
    if password and password_stdin:
        raise ValueError("use either --password or --password-stdin, not both")
    if password:
        first = getpass.getpass("Password: ")
        second = getpass.getpass("Confirm password: ")
        if first != second:
            raise ValueError("passwords do not match")
        if not first:
            raise ValueError("a password cannot be empty")
        return first
    if password_stdin:
        raw = sys.stdin.readline().rstrip("\r\n")
        if not raw:
            raise ValueError("a password cannot be empty")
        return raw
    return None


def _run_with_identity[T](directory: Path, action: Callable[[Identity], Awaitable[T]]) -> T:
    """Open the identity in `directory`, await `action` against it, and close it."""
    with Identity.open(directory) as identity:
        return asyncio.run(_resolve(action(identity)))


async def _resolve[T](result: Awaitable[T]) -> T:
    return await result


@app.command()
def create(directory: Directory) -> None:
    """Create an identity in a new or empty directory."""
    Identity.create(directory).close()


@app.command()
def add(directory: Directory, name: Name, password: PasswordOpt = False, password_stdin: PasswordStdinOpt = False) -> None:
    """Add a principal with a generated key (printed once) or a chosen password."""
    chosen = _read_chosen_key(password, password_stdin)
    key = _run_with_identity(directory, lambda identity: identity.add(name, chosen))
    if chosen is None:
        print(key)


@app.command()
def rekey(directory: Directory, name: Name, password: PasswordOpt = False, password_stdin: PasswordStdinOpt = False) -> None:
    """Rotate a principal's key (printed once) or set a chosen password."""
    chosen = _read_chosen_key(password, password_stdin)
    key = _run_with_identity(directory, lambda identity: identity.rekey(name, chosen))
    if chosen is None:
        print(key)


@app.command()
def remove(directory: Directory, name: Name) -> None:
    """Remove a principal and its role bindings."""
    _run_with_identity(directory, lambda identity: identity.remove(name))


@app.command()
def bind(directory: Directory, name: Name, role: Role) -> None:
    """Bind a principal to a role."""
    _run_with_identity(directory, lambda identity: identity.bind(name, role))


@app.command()
def unbind(directory: Directory, name: Name, role: Role) -> None:
    """Unbind a role from a principal."""
    _run_with_identity(directory, lambda identity: identity.unbind(name, role))


@app.command()
def principals(directory: Directory) -> None:
    """List all principals and their bound roles."""
    for one in _run_with_identity(directory, lambda identity: identity.principals()):
        print(" ".join([one.name, *one.roles]))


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
