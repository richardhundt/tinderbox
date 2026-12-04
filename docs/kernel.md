# The kernel

Plugins, the services between them, and a deployment as a YAML file. It is how a feature that the core does not have is added from outside.

**Status, 2026-12-03:** built on 2026-12-02 on Richard's word ("Yes, build it, but can we have YAML for the config?"). The knowledge server is mountable through it, and since 2026-12-03 the protocol side too: the log, the runtime and the fillers ([runtime.md](runtime.md)). That build changed four things here, listed under "Changed on 2026-12-03". Richard has not reviewed the rules.

## What Richard said

- "If it doesn't have a feature, it should be easy to add plugins (see Cordis from DeepSeek). Extensions could include A2A, MCP, AG-UI, transaction signing and more."
- "can we have YAML for the config? I actually have a real example. I have the DeepSeek harness installed. There's a Cordis patch file in ~/.dsh/profiles/superagent/"

## What it is

```python
class About(Plugin[AboutConfig]):
    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        await ctx.enter(ctx.get(RestApp).include(router))      # taken away again at unmount
```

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
  name: about:About
  config:
    title: The shop's knowledge
- id: webserver
  name: webserver
```

```bash
python -m tinderbox.kernel plan tinderbox.yml     # what would be mounted, in which order
python -m tinderbox.kernel run tinderbox.yml      # mount, run until a task ends, unmount
```

| Concept | What it is | In Cordis, as read from its documents and from Richard's installation |
|---|---|---|
| **Service** | A thing that one plugin provides and others need, named by its type: `KnowledgeService`, `RestApp` | A service on the context |
| **Plugin** | A class that says what it needs and provides, has settings of a type of its own, and has one step, `mount` | A plugin, with what it injects |
| **Context** | What a plugin is handed. What it does through it is undone when the plugin is unmounted. | `ctx`, with its effects |
| **Kernel** | Mounts the plugins in the order of what they need, tells each when all are mounted, and starts their tasks. Stopping is the reverse: the tasks end, then the plugins are unmounted. | The loader |
| **Deployment file** | A YAML list of entries: `id`, `name`, `config`. A root, with patches over it by id. | `cordis.yml` and `cordis.patch.yml` |

It is a piece: `tinderbox.kernel` imports no other package of Tinderbox, and no piece imports it. A package becomes mountable by a plugin *beside* it, in a service or a surface: `tinderbox.service.KnowledgeServer`, `tinderbox.rest.Rest`, `tinderbox.rest.WebServer`, `tinderbox.runtime.ProtocolRuntime`. So the knowledge base, the gate, identity, the log, the host and the fillers do not know that there is a kernel.

## Starting and stopping

| | Starting, in this order | Stopping, in this order |
|---|---|---|
| 1 | Each plugin is mounted, in the order of what it needs. | The tasks end, the last one first. |
| 2 | Each plugin is told that every plugin is mounted: `ctx.ready`. | Each plugin is unmounted, the last one first. That undoes what it did when it was mounted and when it was told. |
| 3 | The tasks start. | |

**The tasks end before any plugin is unmounted.** A task never runs on what another plugin has taken away already: the dispatcher does not ask a filler whose plugin is unmounted, and the web server does not serve a route whose plugin closed what the route reads.

## A plugin and its context

| Member | What |
|---|---|
| `needs`, `provides` | The services that it must be given, and the ones that it gives, each a type. The kernel reads both before anything is mounted. |
| `Plugin[SomeConfig]` | The type of its settings, a subclass of `PluginConfig`. The kernel makes the settings from the entry's `config`; a member that is not known is refused. A base of several plugins is written with a parameter for the settings, whose default is the base's own: `class RoleFiller[C: RoleConfig = RoleConfig](Plugin[C])`, and then `class AgentRole(RoleFiller[AgentConfig])`. |
| `async mount(ctx)` | Its one step. |
| `ctx.get(Service)` | A service that it says it needs. |
| `ctx.provide(Service, it)` | Give a service that it says it provides, until it is unmounted. |
| `await ctx.enter(managed)` | Enter a context manager, plain or async, and leave it at unmount. |
| `ctx.defer(undo)` | Call a function, plain or async, at unmount. |
| `ctx.ready(call)` | Call a function, plain or async, when every plugin is mounted and before any task starts. A plugin does here what needs what the others registered. What it does through its context then is undone at unmount like the rest. |
| `ctx.spawn(run, stop=...)` | Run a coroutine as a task once every plugin is mounted and told so. When the kernel stops, `stop` is called and the task has the grace to end before it is cancelled; with no `stop`, the task is cancelled at once. That is before any plugin is unmounted. |
| `ctx.id`, `ctx.root` | The id of its entry, and the directory that a path in the settings is taken from. |
| `ctx.grace` | How long a task has to end when it is asked to. A plugin hands it on to what it runs, so that both give up together. |

| Rule | |
|---|---|
| KERNEL-1 | Plugins are mounted in the order of what they need, however they are listed, and unmounted in the reverse. Plugins that need nothing of each other keep the order in which they are listed. |
| KERNEL-2 | What cannot be put in order is refused before anything is mounted: a need that no plugin provides (`Unmet`), two plugins that provide one service (`Clash`), plugins that need each other in a circle (`Cycle`). |
| KERNEL-3 | A plugin gets what it says it needs and provides what it says it provides, and nothing else (`NotDeclared`). One that does not provide what it says is `NotProvided`. |
| KERNEL-4 | What a plugin did through its context is undone at unmount, the last thing first. |
| KERNEL-5 | A mount that fails is undone, the plugins before it are unmounted, and the error is raised. The plugins after it are not mounted. |
| KERNEL-6 | A task starts when every plugin is mounted, and each task has ended before any plugin is unmounted, the task that started last first. `run` waits for the first task that ends, unmounts everything, and raises what that task raised. With no task there is nothing to run. |
| KERNEL-7 | A kernel can be started again after it stopped. A service is provided once at a time. |
| KERNEL-8 | Stopping does not wait for ever. A task that does not end within the grace of being asked to is cancelled, and that is logged as a warning: a `stop` that does nothing, and a `stop` that never returns. A task that does not end when it is cancelled is left after the same time, logged as an error. The rest is unmounted all the same. |
| KERNEL-9 | A plugin is told when every plugin is mounted, in the order of mounting and before any task starts; the call may be a coroutine. What it did then is undone at unmount. A call that fails is as a mount that fails: no task starts, everything is unmounted, and the error is raised. A call is made once for each start. |

**The grace** (Richard, 2026-12-02: "Do that", of a grace period with a default of ten seconds). `Kernel(plugins, grace=10.0)`, or `--grace` from a shell. It came from a question of his: two deliberate breaks had been left out because they hung, and looking at why showed that the real kernel would wait for ever for a task whose `stop` did not end it. The web server was such a case: uvicorn waits for an open request with no limit unless it is given one, and a stream of events never ends.

## A deployment file

The form is Cordis's, as DeepSeek's harness uses it: a list of entries, composed from a root and patches.

| Member of an entry | |
|---|---|
| `id` | The name of the entry. A patch finds an entry by it, and a plugin has it as `ctx.id`. |
| `name` | The plugin. A short name is an entry point of the group `tinderbox.plugins`: `knowledge-server`, `identity`, `gate`, `rest`, `knowledge-routes`, `runtime-routes`, `event-routes`, `session`, `cors`, `webserver`, `sqlite-log`, `sqlite-state`, `memory-state`, `runtime`, `function`, `agent`, `decision`, `knowledge-tools`, `bridge`, `trajectory`, `trajectory-routes`, and whatever another installed package names. `module:Class` is a class by its module. In a patch it can be left out for an id that is there. |
| `config` | The plugin's settings. |
| `disabled` | `true`: the entry is not mounted. |

**Patches.** `load("tinderbox.yml")` reads the root, then `tinderbox.patch.yml` beside it when there is one, then each patch that is named, in that order. An entry of a patch with an id that is there changes that entry: an object in `config` is laid over the object that is there, member by member, and anything else, a list too, takes the place of what was there. An entry with a new id is added. So what is the same everywhere is in the root, and a machine's own port and directory are in a patch.

**A patch that names another plugin for an id keeps the settings that are there.** A patch lays settings over; it does not make them again, and it takes no member away. So the new plugin is made from the `config` of the plugin before, and one member that it does not know is enough to refuse the entry: `BadEntry: the settings of 'worker' (agent) do not fit`. To put another plugin in the place of one, a patch disables the entry and adds an entry with another id:

```yaml
- id: worker              # the function of the root stands down
  disabled: true
- id: worker-agent        # and an agent fills the same role
  name: agent
  config: {role: Work/worker}
```

`plan` shows the entries as they are composed, before `run` would refuse one.

**No secret in a file.** A setting names where a secret is, as the example of Cordis does with the name of a variable. The knowledge server's signing secret is a file in its directory, and the setting is the directory.

| Rule | |
|---|---|
| CONFIG-1 | A deployment is a YAML list of entries. A member that is not known, an entry with no id, and an id twice in one file are refused (`BadEntry`). A file with nothing in it has no entry. |
| CONFIG-2 | A patch changes an entry by its id and adds one with a new id. The name stays unless the patch gives one; an object is laid over member by member; a list takes the place of a list; a patch can disable an entry. The settings stay under a patch that gives another name. |
| CONFIG-3 | The patch beside the root is laid over it first, and then each patch that is named, in order. |
| CONFIG-4 | A name is a plugin by an entry point of `tinderbox.plugins`, or by `module:Class`. What is not there, and what is no plugin, is refused. The settings of a plugin are the ones that its class is written with, also through a base of several plugins. `member("module:name")` gives any member of a module, for a setting that names a function. |
| CONFIG-5 | Each entry is a plugin with its settings, under its id. Settings that do not fit and an entry that names no plugin are refused, with the id. An entry that is disabled is not mounted. A path in the settings is taken from the root of the kernel. |
| CONFIG-6 | `plan` prints the plugins in the order of mounting, with what each needs and provides. `run` mounts, runs and unmounts, and says what it refused. (`run` also writes what the plugins log, from `--log` up; no test holds that.) |
| CONFIG-7 | From a shell, a path in the settings is taken from the directory of the root file, wherever the command is run from; and the grace is the one of the command, ten seconds when none is given. |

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

`RestApp` is how a plugin adds routes: `rest.include(router)` is a context manager, so `await ctx.enter(...)` takes the routes away at unmount. `rest.share(Service, it)` hands the routes the service that they are over, and `rest.wrap(middleware)` puts a middleware around the app, as `cors` does. The app is built when it is asked for, with the routes that are there then; `WebServer` asks in its task, which starts when every plugin is mounted. A route of a plugin is behind a token when it takes `Seen`, `Admin` or `Caller` of `tinderbox.rest.deps`.

`examples/knowledge-server/` has a deployment with a plugin of its own, `about.py`, which adds one route.

| Rule | |
|---|---|
| PLUGIN-1 | A deployment file mounts the knowledge service, the app, and a plugin of the deployment's own. The plugin's route has the plugin's settings and is behind a token. At unmount the route is taken away and the stores are closed. |
| PLUGIN-2 | The web server serves the app with each plugin's routes, on the port of its settings, until it is stopped. Then `run` returns and everything is unmounted. |
| PLUGIN-3 | The plan of the example names its five plugins in order. A deployment whose knowledge base is not there fails when it is mounted, and says so. |
| PLUGIN-4 | The web server ends within the grace with a request still open: it hands the kernel's grace to uvicorn as the time that an open request has at shutdown. |

## Choices that Claude made

Three were put to Richard before the build; his "Yes, build it" is taken for the first two, as they were recommended.

| Choice | Why, and what it costs |
|---|---|
| **No piece imports the kernel.** A plugin is an adapter beside a package, in a service or a surface. | A piece keeps one concern and knows nothing of how it is mounted. The cost: a piece with no service over it (the log, the host, the fillers) has no plugin yet. |
| **A kernel of our own, and Python's entry points to find plugins.** Not `pluggy`. | `pluggy` has hooks and no services, no "needs" and no undo. This is about 300 lines over the standard library. The cost: it is ours to keep. |
| **`needs` and `provides` are written on the class,** and the order is found before anything is mounted. | A deployment that cannot work is refused whole, with a sentence, before a store is opened. Cordis lets a plugin wait until a service appears; here nothing appears later. |
| **Mount at start, unmount at stop.** No plugin is replaced while the kernel runs. | Cordis starts a dependent again when what it depends on changes. Left out as said. The cost: a change of a deployment file is a restart. |
| **A service is named by its type.** | `ctx.get(RestApp)` is checked by pyright, and a name cannot be written wrong. The cost: two services of one type need two types. |
| **`ctx.get` gives only what the plugin says it needs.** | So the order that the kernel found is the true one. |
| **A task starts when every plugin is mounted.** | The web server then serves an app that has the routes of each plugin, whatever the order of the list. |
| **One grace for the whole kernel,** given to a task twice: once after it is asked, once after it is cancelled. | One number to set. The cost: a plugin cannot have more time than the others, and a task that needs both waits takes twice the grace. |
| **A task that will not end is logged and left,** and the unmounting goes on. | The stores of the other plugins are still closed. Raising instead would hide the error that led to the unmounting. The cost: the process can end with that task still there. |
| **Plain `asyncio` for this:** `asyncio.timeout` around the asking, `asyncio.wait` with a time for the task. Not `asyncio.TaskGroup`, and not `anyio`. | A task group cancels its tasks together, when one fails or the block is left. Here each task is first asked to end, one after the other, and has the grace. |
| **The tasks end before any plugin is unmounted** (2026-12-03; before that, each task ended with its own plugin). | A filler's plugin is mounted after the runtime, so it was unmounted while the dispatcher still ran, and an ask in that gap could fail and park a turn wrongly. The cost: a plugin cannot have its task outlive the unmounting of a later plugin. |
| **`ctx.ready`, and not a second kind of mount.** | It is Cordis's `ready` event. A plugin that needs what the others registered reads it there, so the order of the entries does not matter. The cost: one more moment at which a deployment can fail before it starts. |
| **The patch beside the root is read without being named.** | As `cordis.patch.yml` is beside `cordis.yml`. The cost: a file that is read because of its name. `plan` shows the result. |
| **A list in a patch takes the place of the list.** | There is no good rule for laying one list over another. |
| **A path in the settings is taken from the directory of the root file.** | A deployment can be moved as a directory. |
| **YAML is read with `safe_load`.** | A deployment file is data, and makes no object of Python. |

## Known limits

- **A module of the deployment's own is found from where the command is run.** `about:About` and `desk:carrier` need their module where Python looks, so an example is run from its directory. A path in the settings is taken from the directory of the root file; a module is not.
- **The host has no step before a message is sent or received.** Transaction signing needs both. It is not built: such a step could refuse a message on receipt, and Claude asked for Richard's word on that first.
- **Only a task has the grace.** An undo that a plugin deferred, or the leaving of something that it entered, is awaited with no limit: one that never returns still makes the unmounting wait for ever.
- **uvicorn and the kernel give up at the same moment.** The web server hands uvicorn the grace, rounded up to a whole second. Either uvicorn ends by itself or the kernel cancels it; both unmount.
- **A plugin is trusted.** It runs in the process, with everything that the process can do. Nothing keeps it from a store or a secret.
- **A patch cannot take a member of the settings away,** so it cannot put another plugin under an id whose settings the new plugin does not have: it disables the entry and adds another ("Patches"). The id that an operator sees is then another one.
- **No bundles.** In DeepSeek's harness a package brings entries of its own, and the profile patches them. Here every entry is written in the root or a patch.
- **Nothing checks that a plugin fits this version of Tinderbox.**
- **Nothing enforces "no secret in a file".** It is a convention.
- **Two ways to serve.** `python -m tinderbox.rest DIR` serves a directory with no kernel and no plugin of another's; `python -m tinderbox.kernel run` serves a deployment file.

## Changed on 2026-12-03

With the runtime ([runtime.md](runtime.md)), on Richard's word for that build ("Build it"). The first was in the shape that he saw; the other three came out of the build.

| Change | Before | Why |
|---|---|---|
| The tasks end before any plugin is unmounted. | Each task ended when its own plugin was unmounted. | See the choice above. KERNEL-6 says it now. |
| `ctx.ready(call)` | There was no moment between the last mount and the first task. | An agent is made with the tools that every plugin offered to its role. KERNEL-9. |
| The settings type is read through a base class, and from the default of the base's parameter. | Only `Plugin[Settings]` itself was read, so `AgentRole(RoleFiller[AgentConfig])` had no settings type. | A test of the runtime found it. CONFIG-4. |
| `member("module:name")`; `run` writes the plugins' log lines. | `module:Class` was read for plugins only; `run` wrote nothing but what it refused. | A setting names a function; a deployment that runs a protocol says what is sent. |
