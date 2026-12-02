"""Serve a deployment over HTTP.

    python -m tinderbox.rest DIR --port 8765
"""

import argparse
import sys
from collections.abc import Sequence

import uvicorn

from tinderbox.rest.app import create_app
from tinderbox.service import KnowledgeService


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tinderbox.rest", description="Serve the knowledge service of a directory over HTTP.")
    parser.add_argument("directory", help="a deployment that `python -m tinderbox.service create` made")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args(arguments)
    uvicorn.run(create_app(lambda: KnowledgeService.open(options.directory)), host=options.host, port=options.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
