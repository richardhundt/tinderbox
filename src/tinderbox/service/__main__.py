"""Operator CLI for managing a directory-backed `KnowledgeService`.

    python -m tinderbox.service create DIR --ontology ontology.json
    python -m tinderbox.service load DIR refund.protocol.json
    python -m tinderbox.service grant DIR Refund/support Order:read
    python -m tinderbox.service add DIR desk-agent            # prints the key once
    python -m tinderbox.service bind DIR desk-agent Refund/support

These Typer commands require no token because filesystem write access to the
deployment directory implies operator authority.
"""

from __future__ import annotations

import asyncio
import getpass
import json
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml

from tinderbox.knowledge import Ontology
from tinderbox.service.admin import Administration
from tinderbox.service.service import KnowledgeService

PROGRAM = "python -m tinderbox.service"
ERRORS = (OSError, LookupError, ValueError, PermissionError)
"""Exception types formatted as single-line stderr messages with exit code 1."""

app = typer.Typer(help="A knowledge base for agents: its operator's commands.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Directory = Annotated[Path, typer.Argument(help="The directory of the deployment.")]
Name = Annotated[str, typer.Argument(help="The name of the principal.")]
Role = Annotated[str, typer.Argument(help="The role, by the name of its protocol: Refund/support.")]
Scope = Annotated[str, typer.Argument(help="The scope, noun:verb: Order:read.")]


def _read(file: Path) -> Any:
    text = file.read_text(encoding="utf-8")
    if file.suffix.lower() in (".yml", ".yaml"):
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as error:
            raise ValueError(f"invalid YAML in {file}: {error}") from error
        if not isinstance(data, dict):
            raise ValueError(f"expected a YAML mapping in {file}")
        return data
    return json.loads(text)


def _run_with_service[T](directory: Path, action: Callable[[Administration], Awaitable[T]]) -> T:
    """Open the deployment in `directory`, await `action` via `administration`, and close it."""
    with KnowledgeService.open(directory) as service:
        return asyncio.run(_resolve(action(service.administration)))


async def _resolve[T](result: Awaitable[T]) -> T:
    return await result


@app.command()
def create(directory: Directory, ontology: Annotated[Path, typer.Option(help="Path to the ontology file (JSON or YAML).")]) -> None:
    """Create a deployment in a new or empty directory."""
    KnowledgeService.create(directory, Ontology.model_validate(_read(ontology))).close()


@app.command("ontology")
def show_ontology(directory: Directory) -> None:
    """Print the active ontology as JSON."""
    with KnowledgeService.open(directory) as service:
        print(service.knowledge.ontology.model_dump_json(indent=2))


@app.command()
def replace(directory: Directory, file: Annotated[Path, typer.Argument(help="Path to the new ontology file (JSON or YAML).")]) -> None:
    """Replace the ontology from a JSON or YAML file if existing data conforms to it."""
    _run_with_service(directory, lambda admin: admin.replace_ontology(Ontology.model_validate(_read(file))))


@app.command()
def load(directory: Directory, file: Annotated[Path, typer.Argument(help="The file of the protocol's document.")]) -> None:
    """Load a protocol document so its roles can hold grants."""
    print(_run_with_service(directory, lambda admin: admin.load(_read(file))))


@app.command()
def forget(directory: Directory, protocol: Annotated[str, typer.Argument(help="The name of the protocol.")]) -> None:
    """Unregister all roles of a protocol."""
    _run_with_service(directory, lambda admin: admin.forget(protocol))


@app.command()
def roles(directory: Directory) -> None:
    """List all loaded protocol roles."""
    for role in _run_with_service(directory, lambda admin: admin.roles()):
        print(role)


@app.command()
def grant(directory: Directory, role: Role, scope: Scope) -> None:
    """Grant a noun:verb scope to a role."""
    _run_with_service(directory, lambda admin: admin.grant(role, scope))


@app.command()
def revoke(directory: Directory, role: Role, scope: Scope) -> None:
    """Revoke a scope from a role."""
    _run_with_service(directory, lambda admin: admin.revoke(role, scope))


@app.command()
def grants(directory: Directory) -> None:
    """List all role grants."""
    for role, scopes in _run_with_service(directory, lambda admin: admin.grants()).items():
        for scope in scopes:
            print(f"{role} {scope}")


@app.command()
def stale(directory: Directory) -> None:
    """List grants no longer backed by loaded protocols or the ontology."""
    for role, scope in _run_with_service(directory, lambda admin: admin.stale()):
        print(f"{role} {scope}")


@app.command()
def add(
    directory: Directory,
    name: Name,
    password: Annotated[bool, typer.Option("--password", help="Prompt interactively for a chosen password instead of generating a random key.")] = False,
    password_stdin: Annotated[bool, typer.Option("--password-stdin", help="Read a chosen password from standard input instead of generating a random key.")] = False,
) -> None:
    """Add a principal with a generated key (printed once) or a chosen password."""
    chosen = _read_chosen_key(password, password_stdin)
    key = _run_with_service(directory, lambda admin: admin.add(name, chosen))
    if chosen is None:
        print(key)


@app.command()
def rekey(
    directory: Directory,
    name: Name,
    password: Annotated[bool, typer.Option("--password", help="Prompt interactively for a chosen password instead of generating a random key.")] = False,
    password_stdin: Annotated[bool, typer.Option("--password-stdin", help="Read a chosen password from standard input instead of generating a random key.")] = False,
) -> None:
    """Rotate a principal's key (printed once) or set a chosen password."""
    chosen = _read_chosen_key(password, password_stdin)
    key = _run_with_service(directory, lambda admin: admin.rekey(name, chosen))
    if chosen is None:
        print(key)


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


@app.command()
def remove(directory: Directory, name: Name) -> None:
    """Remove a principal and its role bindings."""
    _run_with_service(directory, lambda admin: admin.remove(name))


@app.command()
def bind(directory: Directory, name: Name, role: Role) -> None:
    """Bind a principal to a role."""
    _run_with_service(directory, lambda admin: admin.bind(name, role))


@app.command()
def unbind(directory: Directory, name: Name, role: Role) -> None:
    """Unbind a role from a principal."""
    _run_with_service(directory, lambda admin: admin.unbind(name, role))


@app.command()
def principals(directory: Directory) -> None:
    """List all principals and their bound roles."""
    for one in _run_with_service(directory, lambda admin: admin.principals()):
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
