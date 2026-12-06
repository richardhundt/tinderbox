"""MCP server tool integration for protocol roles.

Configure one plugin entry per MCP server::

    - id: shell
      name: mcp
      config:
        roles: [Work/worker]
        module: kindling.shell        # or `command:`, or `url:`
        prefix: shell

Knowledge tools read the knowledge base, and knowledge-base writes happen
through protocol messages. External actions (workspace files, shell commands)
are provided by MCP servers that enforce their own sandboxing. This plugin
exposes an MCP server's tools to configured agent roles and attaches the
calling turn's metadata (protocol, role, and enactment keys) to every tool
invocation via MCP ``_meta``.

Requires the optional MCP client extra: ``pip install 'tinderbox[mcp]'``.

Layer boundary:
    Surface package. Imports ``tinderbox.runtime``, ``tinderbox.actors``
    (``TurnContext``), Pydantic AI's MCP toolset, and the Firebox kernel.
    No other package imports it.

See ``docs/mcp.md`` for rules, design choices, and limits.
"""

from tinderbox.mcp.plugin import McpConfig, McpTools

__all__ = ["McpConfig", "McpTools"]
