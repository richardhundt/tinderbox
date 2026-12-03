"""The knowledge service from a shell: what its operator does.

    python -m tinderbox.service create DIR --ontology ontology.json
    python -m tinderbox.service load DIR refund.protocol.json
    python -m tinderbox.service grant DIR Refund/support Order:read
    python -m tinderbox.service add DIR desk-agent            # prints the key, this once
    python -m tinderbox.service bind DIR desk-agent Refund/support

Whoever can write the files of a deployment is its operator: nothing here
asks for a token.  The commands are Typer's.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Annotated, Any

import typer

from tinderbox.knowledge import Ontology
from tinderbox.service.admin import Administration
from tinderbox.service.service import KnowledgeService

PROGRAM = "python -m tinderbox.service"
ERRORS = (OSError, LookupError, ValueError, PermissionError)
"""What a command says in one line and ends with 1 for."""

app = typer.Typer(help="A knowledge base for agents: its operator's commands.", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

Directory = Annotated[Path, typer.Argument(help="The directory of the deployment.")]
Name = Annotated[str, typer.Argument(help="The name of the principal.")]
Role = Annotated[str, typer.Argument(help="The role, by the name of its protocol: Refund/support.")]
Scope = Annotated[str, typer.Argument(help="The scope, noun:verb: Order:read.")]


def _read(file: Path) -> Any:
    return json.loads(file.read_text(encoding="utf-8"))


def done[T](directory: Path, action: Callable[[Administration], Awaitable[T]]) -> T:
    """Open the deployment of *directory*, do *action* as its operator,
    and close it."""
    with KnowledgeService.open(directory) as service:
        return asyncio.run(_awaited(action(service.administration)))


async def _awaited[T](given: Awaitable[T]) -> T:
    return await given


@app.command()
def create(directory: Directory, ontology: Annotated[Path, typer.Option(help="The file of the ontology, as JSON.")]) -> None:
    """Make a deployment in a new or empty directory."""
    KnowledgeService.create(directory, Ontology.model_validate(_read(ontology))).close()


@app.command("ontology")
def show_ontology(directory: Directory) -> None:
    """Print the ontology."""
    with KnowledgeService.open(directory) as service:
        print(service.knowledge.ontology.model_dump_json(indent=2))


@app.command()
def replace(directory: Directory, file: Annotated[Path, typer.Argument(help="The file of the new ontology, as JSON.")]) -> None:
    """Replace the ontology by the one in a file, when what is there fits it."""
    done(directory, lambda admin: admin.replace_ontology(Ontology.model_validate(_read(file))))


@app.command()
def load(directory: Directory, file: Annotated[Path, typer.Argument(help="The file of the protocol's document.")]) -> None:
    """Load a protocol from the file of its document, so that its roles can hold grants."""
    print(done(directory, lambda admin: admin.load(_read(file))))


@app.command()
def forget(directory: Directory, protocol: Annotated[str, typer.Argument(help="The name of the protocol.")]) -> None:
    """Forget the roles of a protocol."""
    done(directory, lambda admin: admin.forget(protocol))


@app.command()
def roles(directory: Directory) -> None:
    """Print each role of the protocols that are loaded."""
    for role in done(directory, lambda admin: admin.roles()):
        print(role)


@app.command()
def grant(directory: Directory, role: Role, scope: Scope) -> None:
    """Give a role a scope, noun:verb."""
    done(directory, lambda admin: admin.grant(role, scope))


@app.command()
def revoke(directory: Directory, role: Role, scope: Scope) -> None:
    """Take a scope from a role."""
    done(directory, lambda admin: admin.revoke(role, scope))


@app.command()
def grants(directory: Directory) -> None:
    """Print each grant."""
    for role, scopes in done(directory, lambda admin: admin.grants()).items():
        for scope in scopes:
            print(f"{role} {scope}")


@app.command()
def stale(directory: Directory) -> None:
    """Print the grants that the protocols and the ontology no longer bear."""
    for role, scope in done(directory, lambda admin: admin.stale()):
        print(f"{role} {scope}")


@app.command()
def add(directory: Directory, name: Name) -> None:
    """Make a principal and print its key, this once."""
    print(done(directory, lambda admin: admin.add(name)))


@app.command()
def rekey(directory: Directory, name: Name) -> None:
    """Give a principal another key and print it, this once."""
    print(done(directory, lambda admin: admin.rekey(name)))


@app.command()
def remove(directory: Directory, name: Name) -> None:
    """Remove a principal."""
    done(directory, lambda admin: admin.remove(name))


@app.command()
def bind(directory: Directory, name: Name, role: Role) -> None:
    """Let a principal act as a role."""
    done(directory, lambda admin: admin.bind(name, role))


@app.command()
def unbind(directory: Directory, name: Name, role: Role) -> None:
    """Take a role from a principal."""
    done(directory, lambda admin: admin.unbind(name, role))


@app.command()
def principals(directory: Directory) -> None:
    """Print each principal and its roles."""
    for one in done(directory, lambda admin: admin.principals()):
        print(" ".join([one.name, *one.roles]))


def main(arguments: Sequence[str] | None = None) -> int:
    """Run a command, and give the code that the shell gets: 0; 1, with
    what was wrong in one line on the standard error; or 2, in Typer's own
    words, for a command that is written wrong."""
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
