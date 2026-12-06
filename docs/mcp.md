# MCP server tools

The `mcp` plugin (`tinderbox.mcp:McpTools`) exposes the tools of a single MCP server to configured protocol roles and attaches the calling turn's metadata to every tool call in MCP `_meta`.

## Purpose

Tinderbox's two-phase agent turn preserves write-model/read-model separation between protocols and the knowledge base, where knowledge-base writes happen only through protocol messages. It does not preclude tools with side effects outside the knowledge base. MCP servers provide that extension point—for example, giving agents sandboxed workspace or shell tools (as in `knap`, which ran shells in Docker containers further sandboxed with bubblewrap and git worktrees).

Tinderbox therefore supports two categories of agent tools:

| Tool category | Scope and side effects | Plugin |
|---|---|---|
| Knowledge tools | Read-only access to the knowledge base under the active turn role's gate scopes. Knowledge-base writes occur only through protocol messages. | `knowledge-tools` ([tools.md](tools.md)) |
| MCP server tools | Arbitrary actions outside the knowledge base (workspace files, shell commands, external systems). Sandboxing is enforced by the MCP server. | `mcp` (this document) |

## Lessons from `knap`

`knap` is the software-factory prototype in `flint-platform` (reviewed for design context only; no code was copied):

- **Separate server process over HTTP:** deployments configured the server by URL, and its tools joined the catalog under the server name (e.g. `shell/read_file`).
- **Per-task workspaces:** the server owned one isolated workspace per task, so every tool call had to be routed to the calling task's workspace.
- **Turn identity in MCP `_meta`:** `knap` forwarded turn metadata in `_meta` rather than adding a task ID argument to every tool (which leaks plumbing to the model) or spawning a fresh server process per turn (which incurs cold-start overhead on every turn).
- **Server-owned sandboxing:** `knap` confined commands with `sandbox-exec` on macOS and `bubblewrap` on Linux, refusing to start without a sandbox.

## Pydantic AI integration

Pydantic AI (`>=2.77`) provides `pydantic_ai.mcp.MCPToolset`, which implements `AbstractToolset` and integrates directly with `Toolsets.offer`. It connects to an HTTP URL, spawns a stdio subprocess, or wraps an in-process server. Its `process_tool_call` hook receives `RunContext[TurnContext]` and can inject request metadata, which the MCP transport forwards as `_meta`.

The plugin requires Tinderbox's optional MCP extra (`pydantic-ai-slim[mcp]>=2.77`, using `fastmcp`'s `StdioTransport`):

```bash
pip install 'tinderbox[mcp]'
```

## Plugin API and configuration

```python
class McpConfig(PluginConfig):
    roles: list[str]
    """Protocol-qualified roles receiving the server's tools (e.g., `Work/worker`)."""
    url: str | None = None
    """HTTP URL of a remote MCP server."""
    module: str | None = None
    """Python module to run as a stdio MCP server via `python -m` using the deployment's interpreter."""
    command: list[str] | None = None
    """Command and arguments to spawn as a stdio MCP server."""
    env: dict[str, str] = {}
    """Environment variables for a spawned stdio server (does not inherit the deployment's environment)."""
    prefix: str | None = None
    """Optional prefix prepended to tool names exposed to the model (e.g., `shell` -> `shell_read_file`)."""
    timeout: float = 60.0
    """Timeout in seconds for server initialization and each tool call."""


class McpTools[C: McpConfig = McpConfig](Plugin[C]):
    """Firebox plugin that exposes one MCP server's tools to configured roles."""

    needs = (Toolsets,)

    async def mount(self, ctx: Context) -> None: ...

    def env(self, ctx: Context) -> dict[str, str]:
        """Return environment variables for a spawned stdio server."""

    def toolset(self, root: Path, env: dict[str, str] | None = None) -> AbstractToolset[TurnContext]:
        """Build the `MCPToolset` for this entry, spawning stdio servers with `root` as working directory."""

    async def call(self, ctx: RunContext[TurnContext], call_tool: CallToolFunc, name: str, arguments: dict[str, Any]) -> ToolResult:
        """Invoke `call_tool` with turn metadata attached in MCP `_meta`."""

    def meta(self, context: TurnContext) -> dict[str, Any]:
        """Build the MCP `_meta` payload containing protocol name, role, and enactment keys under `tinderbox`."""
```

Example deployment entry:

```yaml
- id: shell
  name: mcp
  config:
    roles: [Work/worker]
    module: kindling.shell
    prefix: shell
```

| Aspect | Behavior |
|---|---|
| Entry point `mcp` | Maps to `tinderbox.mcp:McpTools`. Each plugin entry manages one MCP server. |
| `mount(ctx)` | Builds the toolset via `toolset(ctx.root, self.env(ctx))`, registers it for `config.roles` via `Toolsets.offer` (failing immediately if any role is unknown to the runtime), and enters the toolset to start or connect to the server until unmount. |
| `url`, `module`, or `command` | `McpConfig.one_server` requires exactly one of the three (and rejects an empty `command`). `module` and `command` spawn a stdio subprocess (`StdioTransport` with `keep_alive=False`) in the deployment's root directory and terminate it on unmount. |
| `env(ctx)` | Spawned stdio servers do not inherit the deployment's environment, keeping deployment secrets out of tool servers. They receive only the MCP client's minimal default environment plus `env(ctx)` (defaulting to `dict(self.config.env)`). Subclasses parameterize `McpTools[MyMcpConfig]`, declare any extra `needs = (MyService,)` (`Toolsets` and parent `needs` are inherited automatically), and override `env(ctx)` to inject derived variables. |
| `meta(context)` | Attaches `{"tinderbox": {"protocol": ..., "role": ..., "keys": ...}}` to every tool call in MCP `_meta` via `call(...)` so workspace-owning servers can route each call to the right enactment. |
| Tool failures | Exceptions raised by an MCP tool are returned to the model as tool errors so the turn can continue, consistent with refused knowledge tools. |
| Trajectory recording | MCP tool calls and results appear in the turn's trajectory alongside all other tool calls ([trajectory.md](trajectory.md)), recording external actions even though they are not protocol log entries. |

## Reading turn metadata on the server

The MCP server receives turn metadata in request `_meta` under the key `"tinderbox"`. In `fastmcp` 4, a tool reads it from `Context` as a plain dictionary:

```python
from fastmcp import Context, FastMCP

server = FastMCP("shell")


@server.tool
def whoami(ctx: Context) -> dict:
    meta = ctx.request_context.meta if ctx.request_context is not None else None
    turn = (meta or {}).get("tinderbox") or {}
    return {"protocol": turn["protocol"], "role": turn["role"], "keys": turn["keys"]}
```

| Key | Value |
|---|---|
| `protocol` | Protocol name (e.g. `"Work"`), not the content hash carried in log entries and turns. |
| `role` | Role name within the protocol (e.g. `"worker"`). |
| `keys` | Enactment entry keys as a dict (e.g. `{"taskId": "T-1"}`). |

Metadata does not include an attempt counter. If a turn fails and is dispatched again, the retry reaches the server with the same `protocol`, `role`, and `keys`, allowing the server to resume in the same workspace (Kindling notes 023 and 027).

## Rules

| Rule | Guarantee |
|---|---|
| MCP-1 | `McpTools` offers its server's tools to every role listed in `config.roles` and to no other roles, for the lifetime of the mounted plugin. |
| MCP-2 | An agent acting as a configured role can invoke the server's tools during Work and receive their results. |
| MCP-3 | Every tool call carries the turn's `protocol`, `role`, and enactment `keys` in `_meta["tinderbox"]`. Concurrent turns for different enactments each reach the server with their own keys. |
| MCP-4 | If an MCP tool raises an exception, the failure is returned to the model as a tool error and the turn continues. |
| MCP-5 | A config entry specifying zero or more than one of `url`, `module`, and `command`—or an empty `command`—is rejected when reading the deployment (`BadEntry`). An unknown runtime role or a server that fails to start fails plugin mount (and halts startup under `--strict`). |
| MCP-6 | A stdio server subprocess started by `McpTools` terminates promptly when the plugin is unmounted. |
| MCP-7 | A spawned stdio server receives the variables specified in `config.env` and does not inherit variables from the deployment's process environment. |

Tests run against a real local MCP server in the test suite spawned as a subprocess, including an end-to-end agent turn using Pydantic AI's `FunctionModel`. No test contacts a real model endpoint.

## Design choices

1. **Optional package extra (`tinderbox.mcp` via `pip install 'tinderbox[mcp]'`).** Any application giving agents workspace tools needs MCP integration, while deployments without MCP avoid pulling in the MCP client dependencies. *Alternative considered:* implementing the plugin inside Kindling first (like Kindling's `Parts` plugin) to test the extension seam externally.
2. **No sandboxing inside `McpTools`.** Enforcing filesystem or process isolation is the MCP server's responsibility, matching `knap`.
3. **No read/write tool effect tagging.** Unlike `flint-platform` (which tagged tools with `read`/`write` effects and restricted roles accordingly), Tinderbox grants all tools of a configured server to its listed roles. *Trade-off:* giving a reviewer only read tools requires running a separate read-only server entry.
4. **No principal in `_meta`.** `_meta["tinderbox"]` carries `protocol`, `role`, and `keys` only, because actors in Tinderbox do not own individual principals.
5. **No built-in server authentication** beyond what the server URL or environment variables carry. Remote authenticated MCP servers are not yet designed.

## Out of scope

- Exposes MCP tools only; MCP resources and prompts are not read.
- Does not restart a crashed MCP server internally; the plugin fails and any restart policy belongs to the supervisor.
- Does not restrict what a server can do; configuring an MCP server grants it the same trust level as a plugin.

## Changes from the initial design

| Initial design | Implemented behavior |
|---|---|
| `url` or `command` only | Added `module` to launch a Python module via `sys.executable -m`, avoiding dependence on which `python` appears first in `PATH`. |
| Invalid server config "fails the plugin" | `McpConfig.one_server` rejects missing/conflicting server fields or an empty `command` earlier, during deployment config parsing (`BadEntry`). |
| Subprocess inherits deployment environment plus `env` | Subprocess does **not** inherit the deployment environment (MCP-7). Keeping the MCP client's minimal default environment prevents leaking deployment secrets to tool servers. |
| Relative paths in `command` and `env` resolved against deployment root | The subprocess launches with `cwd` set to the deployment root directory, so relative arguments resolve naturally. |
| Six rules | Expanded to seven rules by adding MCP-7 for environment isolation. |
| Process teardown unspecified | `StdioTransport` defaults to keeping subprocesses alive across sessions; the first MCP-6 run left the server alive after unmount. `McpTools` now sets `keep_alive=False`. |
| Raised tool error returned as a failed call | Preserved; in Pydantic AI (`>=2.77`), the model receives the error message as a retryable tool result. |
