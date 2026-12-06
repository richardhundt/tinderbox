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


class McpTools[C: McpConfig = McpConfig](Plugin[C]):
    """Firebox plugin that exposes one MCP server's tools to configured roles.

    Subclass hooks:
        - ``env(ctx)``: build the environment dictionary for a spawned stdio server.
        - ``toolset(root, env)``: customize MCP toolset creation.
        - ``meta(context)``: customize the per-call MCP ``_meta`` payload.
    """

    needs = (Toolsets,)

    def __init_subclass__(cls, **more: Any) -> None:
        super().__init_subclass__(**more)
        merged: list[type] = []
        for base in reversed(cls.__mro__):
            for service in base.__dict__.get("needs", ()):
                if service not in merged:
                    merged.append(service)
        cls.needs = tuple(merged)

    async def mount(self, ctx: Context) -> None:
        toolset = self.toolset(ctx.root, self.env(ctx))
        # Validate and register roles first so an unknown role fails before starting the server.
        await ctx.enter(ctx.get(Toolsets).offer(self.config.roles, toolset))
        # Connect to (or start) the MCP server for the lifetime of this plugin.
        await ctx.enter(toolset)

    def env(self, ctx: Context) -> dict[str, str]:
        """Return environment variables for a spawned stdio server."""
        return dict(self.config.env)

    def toolset(self, root: Path, env: dict[str, str] | None = None) -> AbstractToolset[TurnContext]:
        """Build the ``MCPToolset`` for this entry, spawning stdio servers with ``root`` as working directory."""
        if self.config.url is not None:
            client: Any = self.config.url
        else:
            program, *arguments = self.config.command if self.config.command is not None else [sys.executable, "-m", str(self.config.module)]
            server_env = dict(self.config.env) if env is None else dict(env)
            # Disable keep_alive so the stdio subprocess exits when the toolset closes on unmount.
            client = StdioTransport(program, arguments, env=server_env or None, cwd=str(root), keep_alive=False)
        toolset: MCPToolset[TurnContext] = MCPToolset(client, process_tool_call=self.call, init_timeout=self.config.timeout, read_timeout=self.config.timeout)
        return toolset if self.config.prefix is None else toolset.prefixed(self.config.prefix)

    async def call(self, ctx: RunContext[TurnContext], call_tool: CallToolFunc, name: str, arguments: dict[str, Any]) -> ToolResult:
        """Invoke ``call_tool`` with turn metadata attached in MCP ``_meta``."""
        return await call_tool(name, arguments, metadata=self.meta(ctx.deps))

    def meta(self, context: TurnContext) -> dict[str, Any]:
        """Build the MCP ``_meta`` payload containing protocol name, role, and enactment keys under ``tinderbox``."""
        return {"tinderbox": {"protocol": context.protocol.name, "role": context.turn["role"], "keys": dict(context.turn["record"]["entry"])}}
