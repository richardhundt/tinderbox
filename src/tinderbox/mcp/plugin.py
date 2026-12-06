"""The plugin ``mcp``: one entry is one MCP server, and the plugin offers
the server's tools to the roles that the entry names."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Self

from fastmcp.client.transports import StdioTransport
from pydantic import model_validator
from pydantic_ai import RunContext
from pydantic_ai.mcp import CallToolFunc, MCPToolset, ToolResult
from pydantic_ai.toolsets import AbstractToolset

from firebox import Context, Plugin, PluginConfig
from tinderbox.actors import TurnContext
from tinderbox.runtime import Toolsets


class McpConfig(PluginConfig):
    roles: list[str]
    """The roles that get the server's tools, each qualified by the name
    of its protocol: ``Work/worker``."""
    url: str | None = None
    """The server, over HTTP."""
    module: str | None = None
    """Or a Python module that is the server.  The plugin runs it with the
    deployment's own interpreter, as ``python -m``, and talks to it over
    its standard input and output."""
    command: list[str] | None = None
    """Or the server as any program: the program and its arguments."""
    env: dict[str, str] = {}
    """Variables that are added to the environment of a server that the
    plugin starts.  Such a server does not inherit the deployment's
    environment."""
    prefix: str | None = None
    """What the name of each tool begins with, for the model: ``shell``
    gives ``shell_read_file``."""
    timeout: float = 60.0
    """The seconds that the server has to answer, when it starts and for
    each call."""

    @model_validator(mode="after")
    def one_server(self) -> Self:
        named = [name for name in ("url", "module", "command") if getattr(self, name) is not None]
        if len(named) != 1:
            raise ValueError(f"an mcp entry names its server by one of url, module and command: this one names {', '.join(named) or 'none'}")
        if self.command is not None and len(self.command) == 0:
            raise ValueError("the command of an mcp entry is empty")
        return self


class McpTools(Plugin[McpConfig]):
    """Offers the tools of one MCP server to some roles.

    A subclass can override one step: ``toolset`` makes the toolset, and
    ``meta`` returns what a call tells the server about its turn.
    """

    needs = (Toolsets,)

    async def mount(self, ctx: Context) -> None:
        toolset = self.toolset(ctx.root)
        # The roles are checked first: a role that the runtime does not have starts no server.
        await ctx.enter(ctx.get(Toolsets).offer(self.config.roles, toolset))
        # The server is connected, or started, now, and for as long as this plugin is mounted.
        await ctx.enter(toolset)

    def toolset(self, root: Path) -> AbstractToolset[TurnContext]:
        """The toolset of the server.  A server that the plugin starts
        runs in *root*, the directory of the deployment."""
        if self.config.url is not None:
            client: Any = self.config.url
        else:
            program, *arguments = self.config.command if self.config.command is not None else [sys.executable, "-m", str(self.config.module)]
            # Not kept alive: the process ends when the toolset is left, which is when this plugin is unmounted.
            client = StdioTransport(program, arguments, env=dict(self.config.env) or None, cwd=str(root), keep_alive=False)
        made: MCPToolset[TurnContext] = MCPToolset(client, process_tool_call=self.call, init_timeout=self.config.timeout, read_timeout=self.config.timeout)
        return made if self.config.prefix is None else made.prefixed(self.config.prefix)

    async def call(self, ctx: RunContext[TurnContext], call_tool: CallToolFunc, name: str, arguments: dict[str, Any]) -> ToolResult:
        """Call the tool, and tell the server which turn calls it."""
        return await call_tool(name, arguments, metadata=self.meta(ctx.deps))

    def meta(self, turn: TurnContext) -> dict[str, Any]:
        """What a call carries in MCP's ``_meta``: under ``tinderbox``,
        the protocol's name, the role, and the keys of the enactment."""
        return {"tinderbox": {"protocol": turn.protocol.name, "role": turn.turn["role"], "keys": dict(turn.turn["record"]["entry"])}}
