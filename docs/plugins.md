# Tinderbox plugins

Tinderbox builds on [firebox](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), the plugin kernel that mounts and orchestrates deployments. This document lists Tinderbox's registered plugins, the HTTP and knowledge-server plugin contracts, Tinderbox's events, and the design choices and limits specific to Tinderbox rather than the kernel.

General kernel documentation and rules (KERNEL-1 to 43 and CONFIG-1 to 10) live in [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), while Tinderbox-specific plugins and conventions remain here. Firebox is published on PyPI with source at [richardhundt/firebox](https://github.com/richardhundt/firebox); Tinderbox depends on `firebox>=0.6` and maintains no vendored copy.

Firebox 0.2.0 and 0.3.0 added live deployment reconfiguration, per-consumer service instances, and a `supervisor` plugin that restarts failed plugins. Firebox 0.4.0 executes each plugin transition in its own task, and startup no longer aborts when a plugin fails to mount unless `--strict` is passed ("Failing and misconfigured deployments"). No built-in Tinderbox plugin mutates a running kernel's plugin list, and only Kindling's deployment file configures `supervisor`. "Known limits" describes current support for live reconfiguration.

## Extension model

- **Plugin-first extensibility.** Capabilities outside the core—such as A2A, MCP, AG-UI, or transaction signing—are added as plugins rather than built into the kernel (inspired by Cordis).
- **YAML deployment configuration.** Deployments are declared in YAML files with optional patch overlays.
- **Explicit accountability.** Plugins can intercept or override core dispatch behavior when needed, and the deployment author remains accountable for understanding and trusting every installed plugin.

## A Tinderbox deployment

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
  name: about:About          # a deployment-specific plugin
  config:
    title: The shop's knowledge
- id: webserver
  name: webserver
```

```bash
python -m firebox plan tinderbox.yml           # print planned plugins in mount order
python -m firebox run tinderbox.yml --strict   # mount, run until Ctrl-C or SIGTERM, unmount
python -m firebox run tinderbox.yml            # keep running even if a plugin fails to mount or faults later
```

```python
class About(Plugin[AboutConfig]):
    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        await ctx.enter(ctx.get(RestApp).include(router))      # removed automatically on unmount
```

**No core component imports the kernel.** Each mountable package exposes its Firebox adapter at the service or surface layer—for example `tinderbox.service.KnowledgeServer`, `tinderbox.rest.Rest`, `tinderbox.rest.WebServer`, and `tinderbox.runtime.ProtocolRuntime`. The underlying components (knowledge base, gate, identity, log, host, and actors) have no dependency on Firebox (`tests/test_components.py`).

## Registered plugin entry points

Every built-in plugin is registered under the `firebox.plugins` entry-point group in `pyproject.toml`, allowing deployment files to reference it by short name.

| Entry point | Class | Needs | Provides | Config fields | Reference |
|---|---|---|---|---|---|
| `knowledge-server` | `tinderbox.service:KnowledgeServer` | — | `KnowledgeService`, `Identity`, `Gate` | `directory` (created by `python -m tinderbox.service create`) | [server.md](server.md) |
| `identity` | `tinderbox.rest:IdentityPlugin` | — | `Identity` | `directory` (created by `python -m tinderbox.identity create`; for deployments without `knowledge-server`) | [server.md](server.md), [identity.md](identity.md) |
| `gate` | `tinderbox.rest:GatePlugin` | — | `Gate` | `directory` (created by `python -m tinderbox.gate create`; for deployments without `knowledge-server`) | [server.md](server.md), [gate.md](gate.md) |
| `rest` | `tinderbox.rest:Rest` | `Identity`, `Gate` | `RestApp` | `title`, `summary` | [server.md](server.md) |
| `knowledge-routes` | `tinderbox.rest:KnowledgeRoutes` | `KnowledgeService`, `RestApp` | — | — | [server.md](server.md) |
| `runtime-routes` | `tinderbox.rest:RuntimeRoutes` | `Runtime`, `RestApp` | — | — | [runtime.md](runtime.md) |
| `event-routes` | `tinderbox.rest:EventRoutes` | `Runtime`, `RestApp` | — | — | [runtime.md](runtime.md) |
| `trajectory-routes` | `tinderbox.rest:TrajectoryRoutes` | `Recorder`, `RestApp` | — | — | [trajectory.md](trajectory.md) |
| `session` | `tinderbox.rest:SessionRoutes` | `RestApp` | — | `cookie` | [server.md](server.md) |
| `cors` | `tinderbox.rest:Cors` | `RestApp` | — | `origins` | [server.md](server.md) |
| `webserver` | `tinderbox.rest:WebServer` | `RestApp` | — | `host`, `port` | [server.md](server.md) |
| `mount` | `tinderbox.rest:MountedGroup` | `RestApp` (+ group needs) | — | `path`, `root`, `include`, `entries`, `isolate` | [server.md](server.md), "Mounted sub-applications" |
| `sqlite-log` | `tinderbox.runtime:LogFile` | — | `Log` | `file` | [runtime.md](runtime.md) |
| `sqlite-state` | `tinderbox.runtime:StateFile` | — | `StateStore` | `file` | [runtime.md](runtime.md) |
| `memory-state` | `tinderbox.runtime:StateInMemory` | — | `StateStore` | — | [runtime.md](runtime.md) |
| `runtime` | `tinderbox.runtime:ProtocolRuntime` | `Log`, `StateStore` | `Runtime`, `Toolsets` | `protocols`, `retry` (`attempts`, `delay`, `factor`, `max_delay`) | [runtime.md](runtime.md) |
| `function` | `tinderbox.runtime:FunctionRole` | `Runtime` | — | `role`, `function` | [runtime.md](runtime.md) |
| `agent` | `tinderbox.runtime:AgentRole` | `Runtime`, `Toolsets` | — | `role`, `model`, `brief`, `instructions`, `prompts`, `limits`, `attempts`, `settings` | [runtime.md](runtime.md) |
| `decision` | `tinderbox.runtime:DecisionRole` | `Runtime` | — | `role`, `model`, `brief`, `instructions`, `prompts`, `ontology`, `threshold`, `settings` | [runtime.md](runtime.md) |
| `trajectory` | `tinderbox.runtime:TrajectoryFile` | `Runtime` | `Recorder` | `file`, `roles`, `max_result_chars`, `retention` | [trajectory.md](trajectory.md) |
| `concurrency-limits` | `tinderbox.limits:ConcurrencyLimits` | `Runtime` | — | `max_concurrent`, `roles` | [limits.md](limits.md) |
| `knowledge-tools` | `tinderbox.tools:KnowledgeToolsPlugin` | `KnowledgeService`, `Toolsets` | — | `roles`, `prefix`, `descriptions`, `limit` | [tools.md](tools.md) |
| `mcp` | `tinderbox.mcp:McpTools` | `Toolsets` | — | `roles`, `url` / `module` / `command`, `env`, `prefix`, `timeout` (requires the `tinderbox[mcp]` extra) | [mcp.md](mcp.md) |
| `bridge` | `tinderbox.bridge:BridgePlugin` | `Log`, `Runtime`, `KnowledgeService` | `Bridge` | `as`, `facts`, `mark` | [bridge.md](bridge.md) |

Firebox itself also registers `group`, which mounts a nested set of entries as a plugin group ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Groups").

## Knowledge server and HTTP plugins

**Changed on 2026-12-03** (when runtime HTTP routes were added; [runtime.md](runtime.md)): the HTTP application is no longer owned by the knowledge service. `rest` provides a `RestApp` containing only authentication routes and requires `Identity` and `Gate`; `knowledge-routes` attaches the knowledge-base and administration endpoints separately. A deployment exposes only the route groups it configures.

Plugins extend the HTTP surface through `RestApp`:

- `rest.include(router)` — context manager registering a FastAPI `APIRouter` until unmount.
- `rest.share(ServiceType, instance)` — context manager exposing a service on app state for FastAPI dependency injection until unmount.
- `rest.wrap(middleware)` — context manager wrapping the application in Starlette middleware (used by `cors`).
- `rest.mount(path, sub_app)` — context manager mounting an isolated sub-application under a path prefix (used by `mount`).
- `rest.build()` — returns a point-in-time `FastAPI` snapshot with all currently attached routes, services, middleware, and sub-applications.
- `rest.serving()` — returns a `DynamicAsgiApp` wrapper that tracks `RestApp.version` and rebuilds the `FastAPI` snapshot whenever plugins attach or detach routes, so changes take effect on the next request without restarting the server. `WebServer` serves `rest.serving()` (PLUGIN-5).

A plugin's routes require authentication when they declare a dependency from `tinderbox.rest.deps` (`Caller`, `ScopedKnowledge`, `Admin`, `RoleDep`, `OperatorDep`, or `Watcher`).

**Secrets stay out of deployment files.** Configuration fields point to where secrets live rather than containing secret values: `knowledge-server` configures the deployment directory containing `token.secret`, and model entries configure `key_env` pointing to an environment variable.

`examples/knowledge-server/` demonstrates a deployment with a custom plugin (`about.py`) that adds a single authenticated route.

| Rule | Guarantee |
|---|---|
| PLUGIN-1 | A deployment file mounts the knowledge service, `rest`, and a deployment-specific plugin. The custom plugin's route reads its plugin settings and requires a bearer token. Unmounting removes the route and closes all backing stores. |
| PLUGIN-2 | `WebServer` serves the application with every mounted plugin's routes on its configured port until stopped, after which `run` returns and all plugins unmount cleanly. |
| PLUGIN-3 | Planning the example deployment lists its five plugins in dependency order. A deployment pointing at a missing knowledge-base directory fails during mount with a clear error. |
| PLUGIN-4 | `WebServer` shuts down within the kernel's grace period even when a request is still open, forwarding the kernel's grace duration to Uvicorn as `timeout_graceful_shutdown`. |
| PLUGIN-5 | `WebServer` serves the live `RestApp` state on every request. When the kernel adds, removes, or replaces a route plugin, the next request sees the updated routes without restarting the server. `RestApp.build()` returns a fixed snapshot as of the call. |

These rules are verified in `tests/rest/test_plugins.py`.

## Tinderbox events

Firebox provides five event dispatch modes ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Events"). Tinderbox emits seven event types:

| Event | Kind | Emitted by | Trigger |
|---|---|---|---|
| `TurnParked` | `Told` | `Runtime` | A turn is parked and awaits operator release |
| `AgentEvent` | `Told` | `Runtime` | An agent emits an AG-UI activity event during a turn |
| `DispatchFinished` | `Told` | `Runtime` | An actor dispatch finishes |
| `AppClosing` | `Told` | `WebServer` | The web server is about to shut down the application |
| `Dispatching` | `Around` | `Runtime` | Wraps each actor dispatch |
| `ModelRequesting` | `Around` | `AgentRole` (`RuntimeEventsCapability`) | Wraps each agent LLM request |
| `ToolCalling` | `Around` | `AgentRole` (`RuntimeEventsCapability`) | Wraps each agent tool execution |

**Notifications vs. interception.** `Told` events are one-way notifications, and built-in Tinderbox observers (such as `TrajectoryFile`) subscribe only to them. `Around` events are waterfalls that let plugins inspect, throttle, modify, or replace core operations. Tinderbox registers no built-in listeners on `ModelRequesting` or `ToolCalling` (and `concurrency-limits` is opt-in for `Dispatching`): with no waterfall listeners installed, behavior is unchanged (`PRINCIPLES.md`, principle 13 and tripwire 9).

**Hooks migrated to Firebox events on 2026-12-04:**

| Previous API | Current mechanism |
|---|---|
| `Runtime.tell(function)` | `TurnParked`, emitted via `parallel` |
| `Runtime.observe(observer)` (`event` and `ended`) | `AgentEvent` and `DispatchFinished`, emitted via `parallel` with listener errors logged so failures never fail a turn |
| `RestApp.closing(function)`, `RestApp.close()` | `AppClosing`, emitted via `emit` by `WebServer.stop()` |
| (New) | `Dispatching`, `ModelRequesting`, and `ToolCalling` waterfalls |
| `Toolsets.offer`, `Runtime.assign`, `Runtime.attach`, `RestApp.include`, `share`, `wrap`, `Gate.own` | Unchanged: these manage service-owned registrations rather than broadcasting signals (matching Cordis). |
| `ctx.ready` | Unchanged: kernel startup ordering hook. |

## Failing and misconfigured deployments

Since Firebox 0.4, a plugin that fails to mount does not abort startup by default ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Starting and stopping"). A plugin whose `mount()` raises becomes `failed`, a plugin missing a required service stays `inactive`, and all other plugins continue mounting while the kernel logs each state. Without `--strict`, a deployment whose bridge lacks write scopes would still run with `bridge` in the `failed` state.

**Tinderbox deployments run with `--strict`.** All Tinderbox docs and examples include `--strict`, which enforces two behaviors:

- **All plugins must mount at startup.** `python -m firebox run --strict` starts no tasks, unmounts everything, and reports each non-active plugin and its error if any plugin fails to mount.
- **Runtime plugin faults stop the deployment.** If a running plugin's task fails with an unhandled error (and no supervisor assumes recovery), the run exits with that error. Tinderbox treats unclassified exceptions as program faults ([runtime.md](runtime.md), [bridge.md](bridge.md)), so a deployment with a failed runtime or bridge terminates loudly rather than silently idling.

Without `--strict`, the process stays alive with the plugin marked `failed`, visible only in logs and `kernel.states()`. Whenever rules in Tinderbox's docs state that an error "starts nothing", they describe a strict start (`Kernel.start(strict=True)` in Python, which Tinderbox's tests use).

## Design choices

Kernel-level choices are documented in [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Design choices".

| Choice | Rationale and trade-off |
|---|---|
| **Keep components free of kernel imports; place plugins at the service and surface layers.** | Each component stays focused on one concern and remains usable standalone without Firebox. Trade-off: each mountable component needs a thin adapter plugin. |
| **Build a custom kernel (`firebox`) with Python entry points instead of `pluggy`.** | `pluggy` offers hooks but lacks service dependency injection, mount ordering, and teardown lifecycles. Trade-off: maintaining the kernel package ourselves. |
| **Treat Tinderbox plugins as static start-to-stop deployments in practice.** | Firebox 0.2.0+ supports hot-adding, removing, and replacing plugins with dependent remounting (as in Cordis; [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Changing a running group"), but most Tinderbox plugins predate hot reload. Trade-off: editing a deployment file still usually means restarting ("Known limits"). |
| **Stop all tasks before unmounting any plugin** (2026-12-03; previously each task stopped when its own plugin unmounted). | Actor plugins mount after `runtime` and therefore unmounted while the dispatcher was still active, risking spurious dispatch failures and parked turns during shutdown. |
| **Use `ctx.ready` rather than a second mount phase.** | Matches Cordis's `ready` hook, letting agents inspect all toolsets offered to their role regardless of plugin order. |
| **Adopt Cordis's deployment file and patch convention.** | Matches DeepSeek's harness layout (`cordis.yml` with an optional adjacent `cordis.patch.yml`). |

## Kernel changes on 2026-12-03

Introduced alongside `tinderbox.runtime` ([runtime.md](runtime.md)):

| Change | Previous behavior | Rationale |
|---|---|---|
| Stop all tasks before unmounting any plugin. | Each task stopped when its owning plugin unmounted. | Prevents shutdown races between actor plugins and the dispatcher (KERNEL-6). |
| Added `ctx.ready(callback)`. | No lifecycle hook existed between the final mount and task startup. | Lets agents resolve all toolsets offered by later plugins (KERNEL-9). |
| Resolve config classes through generic base classes and type parameter defaults. | Only direct `Plugin[Config]` annotations were inspected, leaving `AgentRole(RoleActor[AgentConfig])` without its config type. | Caught by runtime plugin tests (CONFIG-4). |
| Added `member("module:name")` and plugin log output in `firebox run`. | Only `module:Class` plugin imports were resolved; `run` printed only startup errors. | `function` actors reference callables, and running deployments should log dispatched messages. |

## Known limits

Kernel-level limits are listed in [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Limitations". Tinderbox-specific limits are:

- **Live reconfiguration is tested only for route plugins and actor plugins.** Firebox supports applying deployment changes on `SIGHUP` ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Changing a running group"). PLUGIN-5 tests hot-reloading route plugins and ROLE-13 tests hot-reloading actor plugins ([runtime.md](runtime.md)); live replacement of `runtime`, `bridge`, or `knowledge-server` is untested. Manual testing of `examples/knowledge-server` on 2026-12-05 with Firebox 0.3.0 surfaced three behaviors:
  - **Previously, replacing a route plugin had no effect** because `WebServer` built the FastAPI app once at startup. Fixed: `WebServer` now serves `RestApp.serving()` (`DynamicAsgiApp`), picking up changes on the next request (PLUGIN-5).
  - **Replacing `rest` or `knowledge-server` restarts `WebServer`**, because the kernel remounts dependent plugins and closes open connections.
  - **Task exit no longer terminates a kernel run.** Prior to 2026-12-05, Firebox ended a run only when a startup task exited. Since 2026-12-05, task completion never ends a run; only a signal, `ctx.home.finish()`, or `ctx.home.fail(error)` ends it ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Starting and stopping").
- **Brief 404 window during hot plugin replacement.** The kernel unmounts the old plugin before mounting its replacement. Requests arriving in between receive `404` for that plugin's routes, while already in-flight requests finish on the snapshot they started with.
- **No host hooks around message send or receive.** Transaction signing requires both, and a pre-receive hook would allow rejecting incoming messages; this extension point is not yet implemented.
- **Uvicorn and the kernel share the same shutdown deadline.** `WebServer` passes `math.ceil(ctx.grace)` to Uvicorn as `timeout_graceful_shutdown`. Either Uvicorn finishes draining or the kernel cancels its task; in both cases all plugins unmount cleanly.
- **Only three waterfalls exist.** `Dispatching`, `ModelRequesting`, and `ToolCalling`. There are no waterfalls around human message submissions, decision-model requests, or HTTP requests (use Starlette middleware via `RestApp.wrap` for HTTP).
- **Two groups cannot register conflicting routes on a single `RestApp`.** Each group creates its own `RestApp`, and the parent mounts it under a path prefix via `mount` ([server.md](server.md), "Mounted sub-applications").
- **No plugin version compatibility check.** Tinderbox does not verify that external plugins target the installed version of Tinderbox.
- **Two CLI entry points for serving.** `python -m tinderbox.rest DIR` serves a standalone knowledge-server directory without Firebox or external plugins; `python -m firebox run` serves a full deployment file.
