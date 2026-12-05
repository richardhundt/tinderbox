"""An MCP server of the tests: ``python -m notes_server``.  Its tools say
what the server saw of a call."""

from __future__ import annotations

import os
from typing import Any

from fastmcp import Context, FastMCP

server = FastMCP("notes")


@server.tool
def whoami(ctx: Context) -> dict[str, Any]:
    """What the caller said of itself in the request's metadata."""
    meta = ctx.request_context.meta if ctx.request_context is not None else None
    return dict((meta or {}).get("tinderbox") or {})


@server.tool
def shout(text: str) -> str:
    """The text in capitals."""
    return text.upper()


@server.tool
def process() -> int:
    """The id of the server's process."""
    return os.getpid()


@server.tool
def variable(name: str) -> str:
    """A variable of the server's environment, or nothing."""
    return os.environ.get(name, "")


@server.tool
def broken() -> str:
    """A tool that always fails."""
    raise RuntimeError("the disk is full")


if __name__ == "__main__":
    server.run(show_banner=False)
