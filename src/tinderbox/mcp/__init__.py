"""The tools of an MCP server, offered to roles.

    - id: shell
      name: mcp
      config:
        roles: [Work/worker]
        module: kindling.shell        # or `command:`, or `url:`
        prefix: shell

A knowledge tool reads the knowledge base, and a write to the knowledge
base comes from a message.  A tool that acts elsewhere, on the files of a
workspace or in a shell, comes from an MCP server, and that server
confines what its tools do.  This plugin offers such a server's tools to
the roles that an agent acts as.  With each call, the plugin tells the
server which turn makes the call: the protocol, the role and the keys of
the enactment, in MCP's ``_meta``.

It needs the MCP client, which ``pip install 'tinderbox[mcp]'`` installs.
The package is a surface: it imports the runtime, the actors' turn,
Pydantic AI's toolset for MCP and the kernel.  No other package imports
it.  ``docs/mcp.md`` has the rules, the choices and the limits.
"""

from tinderbox.mcp.plugin import McpConfig, McpTools

__all__ = ["McpConfig", "McpTools"]
