"""CLI entry point for serving a knowledge-service directory over HTTP.

Usage::

    python -m tinderbox.rest DIR --port 8765

Provides a Typer shortcut for running a standalone knowledge server without a
deployment file. For multi-plugin deployments defined in a configuration file,
use ``python -m firebox run``.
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
    """Serve a deployment directory's knowledge service over HTTP until interrupted."""
    uvicorn.run(create_app(lambda: KnowledgeService.open(directory)), host=host, port=port)


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the Typer CLI and return its process exit code.

    Args:
        arguments: Command-line arguments, or None to read from ``sys.argv``.

    Returns:
        Integer exit status suitable for ``sys.exit``.
    """
    try:
        app(args=None if arguments is None else list(arguments), prog_name=PROGRAM)
    except SystemExit as ended:
        return ended.code if isinstance(ended.code, int) else int(ended.code is not None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
