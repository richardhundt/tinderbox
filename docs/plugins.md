# Tinderbox's plugins

What Tinderbox adds to [firebox](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), the kernel that mounts it: its plugins by name, the plugins of the knowledge server with their rules, its events, and the choices and limits that are Tinderbox's and not the kernel's.

**Status, 2026-12-05.** The kernel was built on 2026-12-02 as `tinderbox.kernel`, on Richard's word ("Yes, build it, but can we have YAML for the config?"), and is a project of its own, firebox, since 2026-12-04 ("I'm actually thinking of hoisting the kernel into its own top-level package. It's so useful and general."). Its document was split that day: what any application on firebox needs is in firebox's [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), with the kernel's rules (KERNEL-1 to 43 and CONFIG-1 to 10 in firebox 0.4.0), and what is about Tinderbox is here. Firebox is on PyPI since the same day, with its source at [richardhundt/firebox](https://github.com/richardhundt/firebox); Tinderbox requires `firebox>=0.4` and has no copy of it. Richard has not reviewed the rules.

Firebox 0.2.0 and 0.3.0 let a deployment change while it runs, make a service for each consumer, and add a `supervisor` plugin that restarts failed plugins. Firebox 0.4.0 runs each plugin's transitions as a task of its own, and a start no longer refuses a plugin that cannot be mounted ("A wrong deployment"). No part of Tinderbox itself changes the plugins of a running kernel, and no deployment file here but Kindling's has a `supervisor` entry. "Known limits" says what a change to a running deployment does today.

## What Richard said

- "If it doesn't have a feature, it should be easy to add plugins (see Cordis from DeepSeek). Extensions could include A2A, MCP, AG-UI, transaction signing and more."
- "can we have YAML for the config? I actually have a real example. I have the DeepSeek harness installed. There's a Cordis patch file in ~/.dsh/profiles/superagent/"
- On a plugin that changes what a core part does: "if you're going to be overriding core parts that change protocol dispatch behaviour, you're on your own and assumed to have a good reason for it."
- On who answers for a plugin: "The developer remains accountable. Know what the plugin does, or don't install it."

## A deployment of Tinderbox

```yaml
# tinderbox.yml
- id: knowledge
  name: knowledge-server
  config:
    directory: kb
- id: rest
  name: rest
- id: knowledge-routes
  name: knowledge-routes
- id: about
  name: about:About          # a plugin of the deployment's own
  config:
    title: The shop's knowledge
- id: webserver
  name: webserver
```

```bash
python -m firebox plan tinderbox.yml     # what would be mounted, in which order
python -m firebox run tinderbox.yml --strict   # mount, run until it is stopped (Ctrl-C or SIGTERM), unmount
python -m firebox run tinderbox.yml            # the same, but a plugin that is not mounted, or that fails later, does not end the run
```

```python
class About(Plugin[AboutConfig]):
    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        await ctx.enter(ctx.get(RestApp).include(router))      # taken away again at unmount
```

**No piece imports the kernel.** A package becomes mountable by a plugin *beside* it, in a service or a surface: `tinderbox.service.KnowledgeServer`, `tinderbox.rest.Rest`, `tinderbox.rest.WebServer`, `tinderbox.runtime.ProtocolRuntime`. So the knowledge base, the gate, identity, the log, the host and the actors do not know that there is a kernel (`tests/test_pieces.py`).

## The plugins by name

Each is an entry point of the group `firebox.plugins` in Tinderbox's project file, so a deployment file names it by the short name.

| Names | What they mount | Document |
|---|---|---|
| `knowledge-server`, `identity`, `gate`, `rest`, `knowledge-routes`, `session`, `cors`, `webserver` | The knowledge server and its HTTP surface | Below, and [server.md](server.md) |
| `mount` | A group with an app of its own, served under a path of the app above | [server.md](server.md), "An app under a path of another" |
| `sqlite-log`, `sqlite-state`, `memory-state`, `runtime`, `function`, `agent`, `decision` | The log, the state, the runtime and the actors of its roles | [runtime.md](runtime.md) |
| `runtime-routes`, `event-routes` | The routes over the runtime | [runtime.md](runtime.md) |
| `ask-limits` | A limit on how many actors work at the same time, for one role and for all roles together. Without it there is no limit. | [limits.md](limits.md) |
| `knowledge-tools` | The knowledge tools of an agent | [tools.md](tools.md) |
| `mcp` | The tools of an MCP server, for the roles that the entry names. It needs the extra `tinderbox[mcp]`. | [mcp.md](mcp.md) |
| `bridge` | The bridge between the log and the knowledge base | [bridge.md](bridge.md) |
| `trajectory`, `trajectory-routes` | What an agent did inside a turn, and the routes over it | [trajectory.md](trajectory.md) |
| `group` | firebox's own: some entries mounted as a group | [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Groups" |

## The plugins of the knowledge server

| Name | Class | Needs | Provides | Settings |
|---|---|---|---|---|
| `knowledge-server` | `tinderbox.service.KnowledgeServer` | Nothing | `KnowledgeService`, `Identity`, `Gate` | `directory`: a deployment that `python -m tinderbox.service create` made |
| `identity` | `tinderbox.rest.IdentityOf` | Nothing | `Identity` | `directory`: an identity that `python -m tinderbox.identity create` made; for a deployment with no knowledge server |
| `gate` | `tinderbox.rest.GateOf` | Nothing | `Gate` | `directory`: a gate that `python -m tinderbox.gate create` made; for a deployment with no knowledge server |
| `rest` | `tinderbox.rest.Rest` | `Identity`, `Gate` | `RestApp` | `title`, `summary` |
| `knowledge-routes` | `tinderbox.rest.KnowledgeRoutes` | `KnowledgeService`, `RestApp` | Nothing | None |
| `runtime-routes` | `tinderbox.rest.RuntimeRoutes` | `Runtime`, `RestApp` | Nothing | None |
| `event-routes` | `tinderbox.rest.EventRoutes` | `Runtime`, `RestApp` | Nothing | None |
| `session` | `tinderbox.rest.SessionRoutes` | `RestApp` | Nothing | `cookie` |
| `cors` | `tinderbox.rest.Cors` | `RestApp` | Nothing | `origins` |
| `webserver` | `tinderbox.rest.WebServer` | `RestApp` | Nothing | `host`, `port` |

**Changed on 2026-12-03** (with the routes over the runtime, [runtime.md](runtime.md)): the app does not belong to the knowledge service any more. `rest` provides an app with sign-in and no other route, and needs an `Identity`; the knowledge routes are a plugin of their own, `knowledge-routes`. So a deployment has the routes of what it names.

`RestApp` is how a plugin adds routes: `rest.include(router)` is a context manager, so `await ctx.enter(...)` takes the routes away at unmount. `rest.share(Service, it)` hands the routes the service that they are over, and `rest.wrap(middleware)` puts a middleware around the app, as `cors` does. `rest.build()` gives the app with the routes that are there at the call. `rest.serving()` gives an app that follows the `RestApp`: it is built again after a change, so a route that a plugin adds or takes away later is there or gone at the next request. `WebServer` serves that one (PLUGIN-5). A route of a plugin is behind a token when it takes `Seen`, `Admin` or `Caller` of `tinderbox.rest.deps`.

**No secret in a file.** A setting names where a secret is. The knowledge server's signing secret is a file in its directory, and the setting is the directory.

`examples/knowledge-server/` has a deployment with a plugin of its own, `about.py`, which adds one route.

| Rule | |
|---|---|
| PLUGIN-1 | A deployment file mounts the knowledge service, the app, and a plugin of the deployment's own. The plugin's route has the plugin's settings and is behind a token. At unmount the route is taken away and the stores are closed. |
| PLUGIN-2 | The web server serves the app with each plugin's routes, on the port of its settings, until it is stopped. Then `run` returns and everything is unmounted. |
| PLUGIN-3 | The plan of the example names its five plugins in order. A deployment whose knowledge base is not there fails when it is mounted, and says so. |
| PLUGIN-4 | The web server ends within the grace with a request still open: it hands the kernel's grace to uvicorn as the time that an open request has at shutdown. |
| PLUGIN-5 | The web server serves the app as it is at each request. When the kernel replaces, removes or adds a plugin that adds routes, the next request has the new routes, and the server is not started again. `RestApp.build()` gives the app as it is at the call. |

`tests/rest/test_plugins.py` holds them.

## Tinderbox's events

Firebox has the five ways of firing an event ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Events"). These are the events that Tinderbox's parts fire:

| Event | Kind | Fired by | When |
|---|---|---|---|
| `TurnParked` | `Told` | The runtime | A turn is parked |
| `AgentEvent` | `Told` | The runtime | An agent did something inside a turn |
| `AskEnded` | `Told` | The runtime | An ask of an actor ended |
| `AppClosing` | `Told` | The web server | The app is about to close |
| `Asking` | `Around` | The runtime | Around each ask of an actor |
| `ModelRequesting` | `Around` | An agent | Around each request to its model |
| `ToolCalling` | `Around` | An agent | Around each tool that it calls |

**To listen is not to intercept.** The `Told` events tell, and Tinderbox's own plugins use only those: the recorder of trajectories hears what the agents do. An `Around` event is how a plugin changes what another part does. Tinderbox has no listener of its own for any of the three: with none, nothing is different (`PRINCIPLES.md`, principle 13 and tripwire 9).

**Which of Tinderbox's hooks became events** (2026-12-04), and which did not:

| Before | Now |
|---|---|
| `Runtime.tell(function)` | `TurnParked`, fired with `parallel` |
| `Runtime.observe(observer)`, with `event` and `ended` | `AgentEvent` and `AskEnded`, fired with `parallel`, quietly: what a listener raises fails no turn |
| `RestApp.closing(function)`, `RestApp.close()` | `AppClosing`, fired with `emit` by the web server |
| Nothing | `Asking`, `ModelRequesting` and `ToolCalling` |
| `Toolsets.offer`, `Runtime.assign`, `Runtime.attach`, `RestApp.include`, `share`, `wrap`, `Gate.own` | As they were. Each is a list of things that a plugin adds to a service, and not a signal: Cordis keeps such lists in its services too. |
| `ctx.ready` | As it was: it is the kernel's own order of starting. |

## A wrong deployment

Since firebox 0.4 a plugin that cannot be mounted does not stop the start ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Starting and stopping"). A plugin whose `mount` refuses is `failed`, a plugin whose service no plugin provides is `inactive` and waits, and the other plugins are mounted. The log names each. A deployment whose bridge may not write its facts therefore runs, with the bridge failed.

**Tinderbox's deployments run with `--strict`** (Richard, 2026-12-05). The documents and the examples show the command with it. `--strict` means two things:

- **At the start, every plugin must be mounted.** `python -m firebox run --strict` starts no task and unmounts everything again when a plugin is not active, and it names each such plugin with its error.
- **While the deployment runs, a plugin that fails ends the run with its error,** unless a supervisor takes responsibility for it. Tinderbox treats an error that no policy names as a fault of the program ([runtime.md](runtime.md), [bridge.md](bridge.md)). A deployment whose runtime or bridge has failed does no work, so it stops.

Without `--strict`, the process keeps running with the plugin `failed`, and only the log and `kernel.states()` say so. Where a rule in these documents says that something "starts nothing", it speaks of a strict start. `Kernel.start(strict=True)` is the same for a program that starts a kernel itself, and Tinderbox's tests use it.

## Choices that Claude made

Three were put to Richard before the first build; his "Yes, build it" is taken for the first two, as they were recommended. The choices of the kernel itself are in [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Design choices".

| Choice | Why, and what it costs |
|---|---|
| **No piece imports the kernel.** A plugin is an adapter beside a package, in a service or a surface. | A piece keeps one concern and knows nothing of how it is mounted. The cost: each package that is to be mounted needs a plugin written beside it. |
| **A kernel of our own, and Python's entry points to find plugins.** Not `pluggy`. | `pluggy` has hooks and no services, no "needs" and no undo. The cost: it is ours to keep. |
| **Tinderbox's plugins are mounted at the start and unmounted at the stop.** No part of Tinderbox replaces a plugin while the kernel runs. | This was the kernel's own rule until firebox 0.2.0. Since then the kernel can add, remove and replace a plugin while it runs, and it mounts the plugins that depend on a changed plugin again, as Cordis does ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Changing a running group"). Tinderbox's plugins were written before that. The cost: a change of a deployment file is still a restart in practice ("Known limits"). |
| **The tasks end before any plugin is unmounted** (2026-12-03; before that, each task ended with its own plugin). | An actor's plugin is mounted after the runtime, so it was unmounted while the dispatcher still ran, and an ask in that gap could fail and park a turn wrongly. |
| **`ctx.ready`, and not a second kind of mount.** | It is Cordis's `ready` event. An agent is made with the tools that every plugin offered to its role, whatever the order of the entries. |
| **The form of the deployment file is Cordis's,** as DeepSeek's harness uses it: a root, and the patch beside it read without being named. | As `cordis.patch.yml` is beside `cordis.yml`. |

## Changed in the kernel on 2026-12-03

With the runtime ([runtime.md](runtime.md)), on Richard's word for that build ("Build it"). The first was in the shape that he saw; the other three came out of the build.

| Change | Before | Why |
|---|---|---|
| The tasks end before any plugin is unmounted. | Each task ended when its own plugin was unmounted. | See the choice above. KERNEL-6 says it now. |
| `ctx.ready(call)` | There was no moment between the last mount and the first task. | An agent is made with the tools that every plugin offered to its role. KERNEL-9. |
| The settings type is read through a base class, and from the default of the base's parameter. | Only `Plugin[Settings]` itself was read, so `AgentRole(RoleActor[AgentConfig])` had no settings type. | A test of the runtime found it. CONFIG-4. |
| `member("module:name")`; `run` writes the plugins' log lines. | `module:Class` was read for plugins only; `run` wrote nothing but what it refused. | A setting names a function; a deployment that runs a protocol says what is sent. |

## Known limits

The kernel's own are in [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Limitations". These are Tinderbox's.

- **A change to a running deployment is tested for a route plugin only.** Firebox can replace plugins while the kernel runs, and `python -m firebox run` applies the deployment file again on `SIGHUP` ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Changing a running group"). PLUGIN-5 covers a plugin that adds routes, and ROLE-13 a plugin that acts as a role ([runtime.md](runtime.md)). No test covers a change to the runtime itself, the bridge or the knowledge server while they run. A hand run of `examples/knowledge-server` on 2026-12-05, with firebox 0.3.0, showed three things:
  - **A replaced route plugin changed nothing for a caller.** The web server built the app once, when its task started. This is corrected: the web server now serves the app as it is at each request (PLUGIN-5).
  - **A replaced `rest` or `knowledge` starts the web server again.** The kernel mounts the plugins that depend on the replaced plugin again, and the web server is one of them. Open connections are closed.
  - **After such a restart, the run no longer ended when the web server ended.** Firebox ended a run only for a task that began at the start. *Since 2026-12-05 this is no longer a special case:* a run never ends because a task ends. A signal, `ctx.home.finish()` or `ctx.home.fail(error)` ends it ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Starting and stopping").
- **During a change, a request can find a route gone.** The kernel unmounts a plugin before it mounts the plugin that replaces it. A request in between gets `404` for that plugin's routes. A request that is already open stays with the routes that it began with.

- **The host has no step before a message is sent or received.** Transaction signing needs both. It is not built: such a step could refuse a message on receipt, and Claude asked for Richard's word on that first.
- **uvicorn and the kernel give up at the same moment.** The web server hands uvicorn the grace, rounded up to a whole second. Either uvicorn ends by itself or the kernel cancels it; both unmount.
- **Three waterfalls.** `Asking`, `ModelRequesting`, `ToolCalling`. Nothing is around a send by a person, a decision model's request, or an HTTP request but Starlette's middleware.
- **Two groups do not add the same routes to one app.** Each has an app of its own, and the plugin `mount` serves it under a path of the app above ([server.md](server.md), "An app under a path of another"): whoever mounts decides the path.
- **Nothing checks that a plugin fits this version of Tinderbox.**
- **Two ways to serve.** `python -m tinderbox.rest DIR` serves a directory with no kernel and no plugin of another's; `python -m firebox run` serves a deployment file.
