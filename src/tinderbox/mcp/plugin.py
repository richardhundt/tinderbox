"""Firebox plugin ``mcp`` exposing one MCP server's tools to configured roles."""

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
    """Configuration for a single ``mcp`` plugin entry."""

    roles: list[str]
    """Protocol-qualified roles receiving the server's tools (e.g., ``Work/worker``)."""
    url: str | None = None
    """HTTP URL of a remote MCP server."""
    module: str | None = None
    """Python module to run as a stdio MCP server via ``python -m`` using the deployment's interpreter."""
    command: list[str] | None = None
    """Command and arguments to spawn as a stdio MCP server."""
    env: dict[str, str] = {}
    """Environment variables for a spawned stdio server (does not inherit the deployment's environment)."""
    prefix: str | None = None
    """Optional prefix prepended to tool names exposed to the model (e.g., ``shell`` -> ``shell_read_file``)."""
    timeout: float = 60.0
    """Timeout in seconds for server initialization and each tool call."""

    @model_validator(mode="after")
    def one_server(self) -> Self:
        named = [name for name in ("url", "module", "command") if getattr(self, name) is not None]
        if len(named) != 1:
            raise ValueError(f"an mcp entry names its server by one of url, module and command: this one names {', '.join(named) or 'none'}")
        if self.command is not None and len(self.command) == 0:
            raise ValueError("the command of an mcp entry is empty")
        return self


class McpTools(Plugin[McpConfig]):
    """Firebox plugin that exposes one MCP server's tools to configured roles.

    Subclass hooks:
        Override ``toolset`` to customize MCP toolset creation or ``meta`` to
        customize the per-call MCP ``_meta`` payload.
    """

    needs = (Toolsets,)

    async def mount(self, ctx: Context) -> None:
        toolset = self.toolset(ctx.root)
        # The roles are checked first: a role that the runtime does not have starts no server.
        await ctx.enter(ctx.get(Toolsets).offer(self.config.roles, toolset))
        # The server is connected, or started, now, and for as long as this plugin is mounted.
        await ctx.enter(toolset)

    def toolset(self, root: Path) -> AbstractToolset[TurnContext]:
        """Build the ``MCPToolset`` for this entry, spawning stdio servers with ``root`` as working directory."""
        if self.config.url is not None:
            client: Any = self.config.url
        else:
            program, *arguments = self.config.command if self.config.command is not None else [sys.executable, "-m", str(self.config.module)]
            # Not kept alive: the process ends when the toolset is left, which is when this plugin is unmounted.
            client = StdioTransport(program, arguments, env=dict(self.config.env) or None, cwd=str(root), keep_alive=False)
        made: MCPToolset[TurnContext] = MCPToolset(client, process_tool_call=self.call, init_timeout=self.config.timeout, read_timeout=self.config.timeout)
        return made if self.config.prefix is None else made.prefixed(self.config.prefix)

    async def call(self, ctx: RunContext[TurnContext], call_tool: CallToolFunc, name: str, arguments: dict[str, Any]) -> ToolResult:
        """Invoke ``call_tool`` with turn metadata attached in MCP ``_meta``."""
        return await call_tool(name, arguments, metadata=self.meta(ctx.deps))

    def meta(self, turn: TurnContext) -> dict[str, Any]:
        """Build the MCP ``_meta`` payload containing protocol name, role, and enactment keys under ``tinderbox``."""
        return {"tinderbox": {"protocol": turn.protocol.name, "role": turn.turn["role"], "keys": dict(turn.turn["record"]["entry"])}}
