# The tools of an MCP server

The plugin `mcp` offers the tools of one MCP server to the roles that its entry names. It tells the server with each call which turn makes it.

**Status, 2026-12-05:** built by Claude on Richard's word ("Yes, build both"), after the shape that this document was first. "What differs from the shape" is at the end. Kindling's iteration 5 is its first user ([its scope](../apps/kindling/docs/iteration-5.md)). Richard has not reviewed the rules. Richard named MCP as an extension on 2026-12-02 ("Extensions could include A2A, MCP, AG-UI, transaction signing and more"), and [runtime.md](runtime.md) already says where it goes: "a plugin for an MCP server would do the same with Pydantic AI's toolset for it."

## What it is for

Richard, 2026-12-05: "the 2-phase thing guards the write-model read-model separation for the protocol and knowledge base interaction. It doesn't preclude skills which have side effects outside of that context." And: "The escape hatch with MCPs gives you a way to give agents tools which do other things outside of the knowledge base. In `knap` these ran shells in docker containers which were additionally sandboxed with bubblewrap and git worktrees."

So Tinderbox has two kinds of tools:

| Kind | What it may do | Where it comes from |
|---|---|---|
| Knowledge tools | Read the knowledge base, through the scopes of the turn's role. A write to the knowledge base comes from a message. | `knowledge-tools` ([tools.md](tools.md)) |
| Tools of an MCP server | Anything outside the knowledge base: the files of a workspace, a shell. The server confines what its tools do. | The plugin of this shape |

## What knap did

knap is the software factory on the platform. I read its documents for this shape, and none of its code is used.

- **The server is a process of its own, reached over HTTP.** The deployment names it by its URL. Its tools join the catalogue under the server's name: `shell/read_file`.
- **The server owns one workspace for each task.** A call must reach the workspace of the task whose turn made the call.
- **The caller's identity travels in MCP's `_meta`.** knap asked the platform to forward the turn's identity there, because the alternatives were worse: a task id as an argument of every tool puts plumbing into the model's hands, and a process for each turn pays a cold start each time.
- **The sandbox is the server's.** On macOS knap confines commands with `sandbox-exec`, on Linux with bubblewrap, and it refuses to start without one.

## What Pydantic AI gives

The installed Pydantic AI (2.77) has `pydantic_ai.mcp.MCPToolset`. It is a toolset like any other, so `Toolsets.offer` takes it as it is. It connects to a URL, to a command over standard input and output, or to a server object in the same process. Its hook `process_tool_call` receives the run's context, which in Tinderbox carries the turn, and it can add request metadata to the call: that metadata is MCP's `_meta`.

The client needs the package `fastmcp`. It comes with Tinderbox's extra: `pip install 'tinderbox[mcp]'`.

## The plugin

```python
class McpConfig(PluginConfig):
    roles: list[str]
    """The roles that the server's tools are offered to: `Work/worker`."""
    url: str | None = None
    """The server, over HTTP."""
    module: str | None = None
    """Or a Python module that is the server, run by the deployment's own interpreter as `python -m`."""
    command: list[str] | None = None
    """Or the server as any program: the program and its arguments."""
    env: dict[str, str] = {}
    """What is added to the environment of a server that the plugin starts."""
    prefix: str | None = None
    """What each tool's name begins with, for the model: `shell` gives `shell_read_file`."""
    timeout: float = 60.0
    """Seconds that one call may take."""


class McpTools(Plugin[McpConfig]):
    """Offers the tools of one MCP server to some roles."""

    needs = (Toolsets,)

    async def mount(self, ctx: Context) -> None: ...

    def toolset(self, root: Path) -> AbstractToolset[TurnContext]:
        """The toolset of the server.  A subclass makes another."""

    def meta(self, turn: TurnContext) -> dict[str, Any]:
        """What a call tells the server about the turn that makes it."""
```

In a deployment file:

```yaml
- id: shell
  name: mcp
  config:
    roles: [Work/worker]
    module: kindling.shell
    prefix: shell
```

| Piece | What it does |
|---|---|
| `mcp` | The entry point of `tinderbox.mcp:McpTools`. One entry is one server. |
| `mount` | Makes the toolset and offers it to each role of `roles`, until the plugin is unmounted. A role that the runtime does not have fails the plugin, as for `knowledge-tools`. |
| `url`, `module` or `command` | Exactly one of them. With `module` or `command` the plugin starts the server as a process, speaks to it over its standard input and output, and ends it when the plugin is unmounted. The process runs in the deployment's root directory. |
| `env` | A server that the plugin starts does not inherit the deployment's environment, so a secret of the deployment does not reach it. It has the small default environment that the MCP client gives a server, and what `env` adds. |
| `meta(turn)` | Each call carries, in MCP's `_meta` under the key `tinderbox`: the protocol's name, the role, and the keys of the turn's enactment. A server that owns a workspace for each task finds the task there. |
| A tool that fails | The model sees the failure and can go on, as with a knowledge tool that refuses. |
| The trajectory | A call of an MCP tool is in the turn's trajectory like every tool call ([trajectory.md](trajectory.md)). So what an agent did outside the knowledge base is kept, though it is not in the log. |

## What a server reads

A server finds the turn in the request's metadata, under the key `tinderbox`. With `fastmcp` 4 a tool reads it from its context, and it is a plain dictionary:

```python
from fastmcp import Context, FastMCP

server = FastMCP("shell")


@server.tool
def whoami(ctx: Context) -> dict:
    meta = ctx.request_context.meta if ctx.request_context is not None else None
    turn = (meta or {}).get("tinderbox") or {}
    return {"protocol": turn["protocol"], "role": turn["role"], "keys": turn["keys"]}
```

| Key | What it holds |
|---|---|
| `protocol` | The protocol's name, `Work`. It is not the protocol's hash, which an entry of the log and a turn carry. |
| `role` | The role's name within the protocol: `worker`. |
| `keys` | The keys of the turn's enactment, as an object: `{"taskId": "T-1"}`. |

The metadata says nothing about which ask of a turn a call belongs to. A turn that failed and is asked again reaches the server with the same three values, so the server finds whatever the failed ask left behind (Kindling's notes 023 and 027).

## Rules

| Rule | |
|---|---|
| MCP-1 | The plugin offers the tools of its server to each role that its entry names and to no other, until it is unmounted. |
| MCP-2 | An agent at such a role calls a tool of the server while it works, and the result reaches the model. |
| MCP-3 | Each call carries the protocol, the role and the enactment's keys of the turn in `_meta`. Two tasks that are worked at the same time each reach the server with their own keys. |
| MCP-4 | A tool that raises is a failed call that the model sees, and the turn goes on. |
| MCP-5 | An entry that names more than one of `url`, `module` and `command`, or none, is refused when the deployment is read, and so is an empty `command`. A role that the runtime does not have fails the plugin, and so does a server that cannot be started. Under a strict start that starts nothing. |
| MCP-6 | A server that the plugin starts has ended soon after the plugin is unmounted. |
| MCP-7 | A server that the plugin starts has what `env` names in its environment, and does not have a variable of the deployment's own environment. |

The tests use a real MCP server: a small one in the tests' own directory, which the plugin starts as a process. One test runs a turn through the agent harness with a model of the tests. No test calls a model endpoint.

## Choices that Claude made

1. **It is a piece of Tinderbox, as an optional extra:** `tinderbox.mcp`, installed with `pip install 'tinderbox[mcp]'`. Every application that gives an agent a workspace needs it, and the client's package is not needed otherwise. *The other way:* Kindling writes the plugin itself first, as it did with its `Parts` plugin, to show what the seam is like from outside.
2. **The plugin does not sandbox anything.** What a tool may touch is the server's to enforce, as in knap. The plugin's document says so plainly.
3. **No tool is marked as reading or writing.** The platform gave each tool an effect (`read` or `write`) and let a role be limited to reads. Tinderbox has no such setting. A role either gets a server's tools or does not. *Cost:* a reviewer cannot be given the read tools of a server without its write tools, unless the server is run twice.
4. **`_meta` carries the turn's protocol, role and keys, and no principal.** An actor at a role has no principal of its own in Tinderbox.
5. **No authentication towards the server** beyond what the URL and the environment carry. A server on another machine needs more, and that is not designed.

## What it does not do

- It does not read the server's resources or prompts, only its tools.
- It does not restart a server that died: the plugin fails, and a supervisor restarts it by its policy.
- It does not limit what a server does. A deployment that names an MCP server trusts it as it trusts a plugin.

## What differs from the shape

| Shape | As built |
|---|---|
| `url` or `command` | A third way, `module`: a Python module run by the deployment's own interpreter. A deployment written in Python names its server this way, and does not depend on which `python` is first on the path. |
| A wrong entry "fails the plugin" | An entry that names two servers or none is refused earlier, when the deployment is read (`BadEntry`). |
| "The environment of that process, added to the deployment's own" | The server does not inherit the deployment's environment (MCP-7). The MCP client gives a started server a small default environment on purpose, and I kept that: a tool server has no need of the deployment's secrets. |
| "A relative path in `command` and in `env` is taken from the deployment's root" | The process runs in the deployment's root directory, so a relative path in its arguments is taken from there by the program itself. |
| Six rules | Seven. MCP-7 is the environment. |
| Nothing on how the process ends | The MCP client keeps a started server alive between sessions unless it is told not to. The first run of MCP-6 found the server still running after the unmount. The plugin now starts it with `keep_alive=False`. |
| "A tool that raises is a failed call that the model sees" | The same. In the installed Pydantic AI the model gets the error's text as the tool's result, marked as to be tried again. |
