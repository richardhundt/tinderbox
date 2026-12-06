"""Serve the knowledge service of a directory over HTTP.

    python -m tinderbox.rest DIR --port 8765

This command is the short way to run a knowledge server, without a
deployment file.  With a deployment file, ``python -m firebox run`` serves
whatever the file names.  The command is a Typer command.
"""

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from tinderbox.rest.app import create_app
from tinderbox.service import KnowledgeService

PROGRAM = "python -m tinderbox.rest"

app = typer.Typer(help="Serve the knowledge service of a directory over HTTP.", add_completion=False, pretty_exceptions_show_locals=False)


@app.command()
def serve(
    directory: Annotated[Path, typer.Argument(help="A deployment that `python -m tinderbox.service create` made.")],
    host: Annotated[str, typer.Option(help="The address to listen on.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="The port to listen on.")] = 8765,
) -> None:
    """Serve the knowledge service of a directory over HTTP, until it is stopped."""
    uvicorn.run(create_app(lambda: KnowledgeService.open(directory)), host=host, port=port)


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the command, and return its exit code for the shell."""
    try:
        app(args=None if arguments is None else list(arguments), prog_name=PROGRAM)
    except SystemExit as ended:
        return ended.code if isinstance(ended.code, int) else int(ended.code is not None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
