# The runtime

The runtime executes a deployment's protocols by combining a host on a durable log, an actor for each role, and a dispatcher that invokes those actors. It makes the protocol side of Tinderbox mountable as Firebox plugins so that a single deployment file runs protocols alongside their agents.

## Purpose

Previously, running a protocol with its actors required wiring everything manually in a script (as in `examples/returns-desk/agent_desk.py`): opening the log, constructing the host, instantiating each actor, creating the dispatcher, and running it. The kernel could mount the knowledge server, but nothing on the protocol side. With `tinderbox.runtime`, a deployment file declares the entire stack:

```yaml
# examples/returns-desk/tinderbox.yml (abbreviated)
- id: log
  name: sqlite-log
  config: {file: desk.sqlite}
- id: state
  name: sqlite-state
  config: {file: desk.state}
- id: runtime
  name: runtime
  config:
    protocols: [refund.protocol.json]
    retry: {attempts: 3, delay: 2.0}
- id: knowledge
  name: knowledge-server
  config: {directory: kb}
- id: knowledge-tools
  name: knowledge-tools
  config: {roles: [Refund/support]}
- id: support
  name: agent
  config:
    role: Refund/support
    model: {url: http://host:8000/v1, name: the-model, key_env: MODEL_KEY}
    brief: You work at the returns desk of a shop ...
- id: carrier
  name: function
  config: {role: Refund/carrier, function: "desk:carrier"}
```

```bash
python -m firebox run tinderbox.yml --strict
```

## Service layer

`tinderbox.runtime` is the second service layer in Tinderbox. It composes three underlying components—the log, the host, and the actors—without modifying any of them. It owns no private store: every message and every parked turn lives in the log owned by the log component. It has no HTTP dependency.

```python
runtime = Runtime(log, [refund])
with runtime.assign("Refund/support", support), runtime.assign("Refund/carrier", carrier):
    await runtime.run()                # dispatches due turns from the log until stop()
```

| Member of `Runtime` | Purpose |
|---|---|
| `Runtime(log, protocols, *, state=None, policy=None, idle=IDLE, events=None)` | Constructs the host on `log` registering every role of each protocol, with enactment records in `state`. If `state` is `None`, records are held in memory and the host replays the log from the start. Duplicate protocol names raise `DuplicateProtocolError`. If `policy` is `None`, `TRANSIENT` and `PERMANENT` are classified under `RetryPolicy` defaults. If `events` is `None`, a private `firebox.Events` bus is created. |
| `host` | The underlying `Host`, available immediately after construction for starting enactments, submitting messages for human roles, and receiving external messages. |
| `roles()`, `role(name)`, `role_versions(name)`, `name(protocol, role)` | Roles are qualified by protocol name (for example, `Refund/support`), matching the gate. Looking up an unknown role raises `UnknownRoleError`. `role_versions()` returns `(Protocol, local_role)` pairs across active and draining versions (active first). `name()` formats a `(protocol_hash, role)` pair into its protocol-qualified name. |
| `all_protocols()`, `draining()`, `versions(name)` | Inspect hosted protocol versions: `all_protocols()` returns active plus draining protocols keyed by content hash, `draining()` returns only historical versions recovered from the log, and `versions(name)` returns all hosted versions of `name` (active first). |
| `assign(role, actor, *, fault=None, protocol=None)`, `assigned()` | Context manager binding `actor` to `role` until exit. By default (`protocol=None`), binds `actor` to all hosted versions of `role` (active and draining); pass a protocol content hash in `protocol` to bind one specific version. Assigning a second actor to the same `(protocol, role)` raises `DuplicateActorError`. Passing `fault` isolates unclassified exceptions to that actor rather than terminating `run()`. `assigned()` lists roles with an assigned actor. |
| `await run()` | Starts a `Dispatcher` with the currently assigned actors and dispatches due turns until `stop()` is called. Each dispatch runs in its own `asyncio` task ("Concurrent dispatches"). Calling `run()` while already running raises `AlreadyRunningError`. |
| `active_dispatches()` | Lists currently active dispatches (`ActiveDispatch`): role, enactment keys, attempt number, start timestamp, and whether the actor has begun executing. |
| `stop()` | Requests graceful shutdown of `run()`. See "Stopping" below. |
| `emit_agent_event(turn, event)` | Emits an `AgentEvent` on `runtime.events` for activity during `turn`; passed as the agent actor's `observe` callback. |
| `on_dispatch(result)`, `on_parked(parked)` | Subclass hooks invoked for each completed dispatch and each parked turn. By default, `on_dispatch` logs outcomes and `on_parked` logs an error line and emits `TurnParked`. |
| `parked()`, `release(role, keys)` | Operator methods returning parked turns and releasing a parked turn for re-dispatch. |
| `events` | The `firebox.Events` bus on which the runtime emits `TurnParked`, `AgentEvent`, `DispatchFinished`, and the `Dispatching` waterfall. Under the kernel, this is shared with `ctx.events`. |

**A role without an actor is never dispatched.** Messages submitted for that role externally through `host` (or `RoleClient`) are still appended to the log like any other entry.

## Lifecycle

| Phase | Behavior |
|---|---|
| `runtime` mounts | The host replays any log entries written since `state` was last updated (or the entire log for a fresh state). Downstream plugins can use `runtime.host` immediately. Adding new protocols, upgrading an unused protocol or empty log, and draining prior versions of a configured protocol name all preserve stored rows and update the mark; a state store whose log or in-use protocol role set does not match fails mount with `StateMismatchError`. |
| An actor plugin mounts | The plugin builds an actor per targeted version of its role and binds it. By default (`versions: all`), `RoleActor` serves both the active version and any draining versions of that protocol name; set `versions: active` to serve only the active version, or `protocol_hash` to pin an actor to one specific version. An unknown role or a second actor for the same `(protocol, role)` fails the actor plugin's mount; under `--strict`, nothing starts. |
| Tasks start | The dispatcher starts with the actors currently assigned. It first dispatches every role that already has an enabled message, then processes subsequent log entries as they arrive. |
| An actor plugin mounts while running | The runtime registers the actor with the live dispatcher. The actor is immediately dispatched for every pending turn of its role. |
| An actor plugin unmounts while running | The runtime unassigns the actor from the dispatcher. The role stops being dispatched, and its turns remain pending until another actor is assigned. |
| An agent turn begins | The agent receives whatever toolsets are offered to its role at that moment, regardless of plugin ordering or when the offer was registered. |
| The kernel stops | `Runtime.run()` completes before any plugin is unmounted. |

## Concurrent dispatches

The runtime runs each actor dispatch in its own `asyncio` task. The host's dispatcher identifies due turns, and the runtime spawns a task for each ([host.md](host.md), "Single-flight dispatch").

A **single-flight `TurnKey`** identifies one role in one enactment: `(protocol_hash, role, canonical_entry_keys_json)`, such as `Refund/support` in return `R-1`.

| Aspect | Guarantee |
|---|---|
| Different `TurnKey`s | Dispatches run concurrently. This includes two enactments of the same role and two different roles in the same enactment. |
| Same `TurnKey` | At most one dispatch is in flight per `TurnKey`. If the role's record changes while its dispatch is active, the role is dispatched again once the active dispatch finishes. |
| Concurrency limits | The runtime imposes no cap of its own. Concurrency caps are enforced by a plugin subscribing to `Dispatching`; Tinderbox ships `concurrency-limits` (`max_concurrent` and per-role limits; [limits.md](limits.md)). |
| Waiting `Dispatching` listener | A listener that awaits inside `Dispatching` delays only its own dispatch; all other dispatches proceed. |
| Synchronous function actors | A non-async callable blocks the event loop while it executes. Only coroutine actors yield control so other dispatches can run concurrently. |
| Unhandled errors | An unclassified exception not captured by an actor's `fault` callback ends `run()` and propagates (RUNTIME-8). The runtime cancels all other incomplete dispatches first; because cancelled dispatches wrote nothing, their turns remain pending. |
| Log ordering | Messages appear in the log in the order their dispatches complete. |

`runtime.active_dispatches()` returns a list of `ActiveDispatch` dictionaries for all currently active dispatches, ordered by when each dispatch started:

| Key of `ActiveDispatch` | Meaning |
|---|---|
| `role` | Protocol-qualified role name (for example, `Refund/support`). |
| `keys` | Entry keys identifying the enactment (for example, `{"returnId": "R-1"}`). |
| `attempt` | 1-based attempt number for this turn (2 or higher on retries). |
| `since` | Dispatch start time in seconds since the epoch. |
| `begun` | `True` once the actor itself has started executing; `False` while waiting inside a `Dispatching` listener. |

## Stopping

| State of a dispatch when `stop()` is called | Behavior |
|---|---|
| Actor is executing (`begun=True`) | `run()` waits for the dispatch to finish. Either its message is committed to the log or nothing is written. No new turns are dispatched after `stop()`. |
| Waiting in a `Dispatching` listener (`begun=False`) | The runtime cancels the dispatch immediately. Nothing is written and the turn remains pending. |
| Failed and notifying `on_parked` | `run()` waits for `on_parked` to finish. The parked turn is already committed to the log. |
| No active dispatches (waiting on log growth or a retry timer) | `run()` exits immediately. |

Under the kernel, in-flight dispatches receive the kernel's grace period (ten seconds) before cancellation. **A cancelled dispatch writes nothing.** Its turn remains pending and is dispatched again on the next startup with `attempt=1`. A deployment can therefore be stopped at any point without losing or duplicating messages.

## Compiling charters to protocol documents

Deployments list protocol JSON documents under `protocols`, and charter's loader (`load_protocol`) rejects any document that lacks a verifier verdict proving the protocol safe. Generate a verified document from a charter with:

```bash
python -m tinderbox.runtime compile refund.charter       # writes refund.protocol.json beside it
```

The command compiles the charter with charter, runs the verifier to obtain a verdict, and writes the combined document. Options: `--protocol` selects one protocol from a multi-protocol charter, `--out` sets the output file path, and `--budget` sets the maximum states per verifier search (default `3000`). If the verifier establishes safety but its completion verdict is not `proved`, the command still writes the document and prints a warning to `stderr`. In Python, use `compile_protocol(charter, name=None, *, budget=3000)` and `load_protocol(path)`. If a charter lacks the requested protocol or defines multiple protocols without naming one, `compile_protocol` raises `ProtocolNotFoundError`. If the verifier cannot prove safety within the budget, it raises `UnsafeProtocolError` with the verifier's findings and writes no file.

## Plugins

| Entry point | Class | Needs | Provides | Config fields |
|---|---|---|---|---|
| `sqlite-log` | `LogFile` | — | `Log` | `file`: SQLite log path (created if absent) |
| `sqlite-state` | `StateFile` | — | `StateStore` | `file`: SQLite state path (created if absent and populated from the log) |
| `memory-state` | `StateInMemory` | — | `StateStore` | — (holds enactment records in memory) |
| `runtime` | `ProtocolRuntime` | `Log`, `StateStore` | `Runtime`, `Toolsets` | `protocols`: protocol document paths; `retry` (`RetryConfig`): `attempts`, `delay`, `factor`, `max_delay` |
| `runtime-routes` | `tinderbox.rest.RuntimeRoutes` | `Runtime`, `RestApp` | — | — |
| `event-routes` | `tinderbox.rest.EventRoutes` | `Runtime`, `RestApp` | — | — (exposes the log stream at `GET /events`) |
| `trajectory` | `TrajectoryFile` | `Runtime` | `Recorder` | `TrajectoryConfig`: `file`, `roles`, `max_result_chars`, `retention` — records per-turn agent activity beside the log ([trajectory.md](trajectory.md)) |
| `trajectory-routes` | `tinderbox.rest.TrajectoryRoutes` | `Recorder`, `RestApp` | — | — (`GET /trajectories`, `GET /trajectories/events`) |
| `function` | `FunctionRole` | `Runtime` | — | `role`; `function`: `module:name` |
| `agent` | `AgentRole` | `Runtime`, `Toolsets` | — | `role`, `model`, `brief`, `instructions`, `prompts`, `limits`, `attempts`, `settings` |
| `decision` | `DecisionRole` | `Runtime` | — | `role`, `model`, `brief`, `instructions`, `prompts`, `ontology`, `threshold`, `confidence`, `settings` |
| `knowledge-tools` | `tinderbox.tools.KnowledgeToolsPlugin` | `KnowledgeService`, `Toolsets` | — | `roles`, `prefix`, `descriptions`, `limit` |
| `concurrency-limits` | `tinderbox.limits.ConcurrencyLimits` | `Runtime` | — | `max_concurrent`, `roles` ([limits.md](limits.md)) |

**Model configuration (`ModelConfig`).** Each model-driven actor takes `model: {name, url, key_env}`. For an `agent`, `url` points to an OpenAI-compatible chat completions base URL; if `url` is omitted, `name` is passed directly to Pydantic AI as `provider:model`. For a `decision` actor, `url` targets a `/v1/systemone` endpoint. `key_env` names the environment variable holding the API key. Keys never appear in config files or logs; if `key_env` is configured but unset in the environment, mounting fails with `BadEntry` before anything starts. Only the API key comes from the environment—`name` is required in config, and machine-specific values such as `url` and `name` belong in an untracked patch file (for example, `local.yml` in `examples/returns-desk/tinderbox.yml`; see [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Patches"). Pass such machine-local patches explicitly by name, because an unnamed `tinderbox.patch.yml` beside the root file is loaded automatically, including during tests.

**`limits` and `settings` come from Pydantic AI.** `limits` is Pydantic AI's `UsageLimits` (such as `request_limit` and `tool_calls_limit`), validated by Pydantic so unknown fields are rejected. `settings` is passed through to the model as `ModelSettings` (such as `temperature` and `timeout`) without additional schema validation.

**Custom actor plugins** subclass `RoleActor` and implement `actor()`:

```python
class RulesRole(RoleActor[RulesConfig]):                  # RulesConfig subclasses RoleConfig
    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        return RuleSet(protocol, self.config.rules)
```

`protocol` is charter's `charter.model.protocol.Protocol`, `role` is the unqualified role name within that protocol, and the return value is a `tinderbox.host.Actor`: a sync or async callable mapping a `Turn` to a transaction or `None`. Subclasses that declare additional `needs = (MyService,)` automatically inherit `Runtime` (and any parent subclass `needs`) in MRO order.

**Custom actors can declare additional dependencies and mount behavior.** A subclass widens `needs`, calls `await super().mount(ctx)` first to bind its role's actor, and then registers listeners or HTTP routes. For example, Kindling's `Workshop` needs `Runtime` and `RestApp`, resets a workspace in a `Dispatching` listener before another role runs, and exposes an HTTP route (Kindling note 031).

**Role types are documentation for charter readers.** A charter may annotate roles with types such as `User` or `Service`, but Tinderbox does not inspect them: every role is dispatched, retried, parked, and displayed identically (charter specification, section 5.2). Oracles and other deterministic service roles participate in protocols just like any other role: they and their protocols should either never fail or communicate domain failures in-band via protocol messages, reserving exceptions for program bugs (Kindling note 030).

`AgentRole` and `DecisionRole` provide two additional subclass hooks, `model()` and `prompts()`, plus a `kind` class attribute to substitute a custom `AgentActor` or `DecisionActor` subclass.

**Customizing `ProtocolRuntime` and classifying listener errors.** `ProtocolRuntime` provides two subclass hooks: `runtime(log, state, protocols)` to construct a custom `Runtime` subclass, and `policy()` to build the `RetryPolicy`. Exceptions raised inside a `Dispatching` listener propagate out of the turn's actor invocation and are therefore classified by the retry policy just like actor exceptions. Plugins that raise their own retryable or non-retryable turn errors can inherit from `tinderbox.host.TransientError` or `tinderbox.host.PermanentError` so every `RetryPolicy` classifies them automatically without replacing the `runtime` plugin.

## Offering tools to roles

`ProtocolRuntime` provides the `Toolsets` service. Any plugin that supplies tools registers them against protocol-qualified role names, and each agent fetches the toolsets currently offered to its role at the start of every turn. Plugins can therefore offer or withdraw toolsets while an agent is already mounted:

```python
await ctx.enter(ctx.get(Toolsets).offer(["Refund/support"], KnowledgeTools(service)))
```

This keeps agent configuration free of tool lists and tool plugins decoupled from agents. `knowledge-tools` (`KnowledgeToolsPlugin`) uses `Toolsets` for knowledge-base tools ([tools.md](tools.md)), and `mcp` (`McpTools`) uses it to expose tools from an MCP server via Pydantic AI's `MCPToolset` ([mcp.md](mcp.md)).

## External callers: roles and operators

Browser and external clients address server-maintained role state directly rather than holding protocol records client-side. Because the runtime maintains each role's record, concurrent submissions (such as from two open browser tabs) are detected by the engine, which rejects the conflicting second submission with HTTP 409.

```python
desk = runtime.acting("Refund/support")       # caller authenticated as this role
desk.turns()                                  # actionable turns across enactments
desk.submit(transaction, by="alice")          # validated by the engine; envelope records sender

held = await gate.effective_scopes("operator")  # scopes granted to the caller's role by the gate
runtime.operating(held).release("Refund/support", {"returnId": "R-1"})     # requires runtime.parked:write
await runtime.operating(held).consumers()     # consumer progress; requires runtime.consumers:read
```

**Authenticating as a protocol role authorizes acting as that role.** A caller with a token for `Refund/support` can inspect that role's turns and records and submit its messages, and cannot access any other role. No additional scope is required. Authentication and role bindings belong to `Identity` ([identity.md](identity.md)).

**Operating a deployment requires scopes on runtime-owned nouns.** Rather than maintaining a separate list of operators, operational API actions are constrained by gate scopes. Any role—including a protocol role that also needs to observe or manage the whole deployment—can perform the actions for which it holds grants:

| Scope | Grants permission to |
|---|---|
| `runtime.log:read` | Read every log entry on the event stream, regardless of role |
| `runtime.parked:read` | List parked turns |
| `runtime.parked:write` | Release a parked turn for re-dispatch |
| `runtime.consumers:read` | Inspect attached log consumers and their set-aside entries |
| `runtime.consumers:write` | Trigger consumer retries and rewinds |

- **Managed as standard gate grants.** Grant them via `python -m tinderbox.service grant DIR operator runtime.parked:read`, or `python -m tinderbox.gate grant` in deployments without a knowledge server ([gate.md](gate.md)). The HTTP surface queries the gate on every request, so revoking a grant takes effect on the next request.
- **Dot-qualified nouns require explicit grants.** Wildcards such as `*:read` cover ontology entity types only and never match `runtime.*` nouns.
- **Clean separation between runtime and gate.** The HTTP surface fetches the caller's scopes from the gate and passes them to `runtime.operating(scopes)`; `OperatorClient` enforces the checks without `Runtime` importing or calling `Gate`.
- **No authentication for local CLI commands.** `python -m tinderbox.runtime parked` and `release` assume filesystem access to the deployment files.

| Member | Purpose |
|---|---|
| `runtime.acting(role)` | Returns a `RoleClient` scoped to `role`. Raises `UnauthorizedRoleError` if `role` does not belong to any protocol registered on this runtime. |
| `RoleClient.turns(limit=50)` | Returns up to `limit` actionable turns for this role, one per enactment where it can currently send, ordered oldest enactment first. |
| `RoleClient.opening(seed=None)` | Returns the opening turn that starts a new enactment, or `None` if this role cannot initiate one. |
| `RoleClient.record(keys)` | Returns this role's record for the enactment identified by `keys`, or `None` if absent. |
| `RoleClient.keys(turn)` | Extracts the enactment-identifying entry keys present in `turn`'s record. |
| `RoleClient.submit(transaction, *, by, seed=None)` | Submits a filled transaction template as this role and returns the engine's `SubmitResult`. Accepted entries carry `{"by": by}` in their envelope. Raises `ValueError` if `transaction` does not match this role's protocol. |
| `runtime.operating(scopes)` | Returns an `OperatorClient` bound to `scopes`. Each operational method raises `PermissionDeniedError` unless `scopes` grants the required runtime scope. |
| `OperatorClient.parked()`, `OperatorClient.format_parked(parked)`, `OperatorClient.release(role, keys)` | Lists parked turns as `ParkedTurn` dicts (formatted with protocol-qualified role names via `format_parked`), and releases a parked turn for re-dispatch. |
| `runtime.watching(role, scopes)` | Returns an `OperatorClient` if `scopes` grants `runtime.log:read`, or a `RoleClient` if `role` is a protocol role. Raises `UnauthorizedRoleError` if neither condition holds. |
| `OperatorClient.can_see(entry)`, `RoleClient.can_see(entry)` | Visibility predicate for log entries. `OperatorClient.can_see` admits every entry when `runtime.log:read` is held; `RoleClient.can_see` admits only entries for messages sent or received by that role in its protocol. |
| `runtime.attach(name, consumer)` | Context manager attaching a named log `Consumer` until exit. Attaching a duplicate name raises `DuplicateConsumerError`. |
| `runtime.events` | The `firebox.Events` bus ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Events"), shared with the kernel so plugins subscribe via `ctx.on`. Emits three `Told` notifications—`TurnParked`, `AgentEvent`, and `DispatchFinished` (carrying `result: DispatchResult`; listener failures in `AgentEvent` and `DispatchFinished` are logged and never fail a turn; [trajectory.md](trajectory.md), TRAJ-9)—and three `Around` waterfalls with no built-in Tinderbox listeners: `Dispatching` around each actor dispatch, `ModelRequesting` around each agent LLM request (carrying Pydantic AI's `ModelRequestContext`), and `ToolCalling` around each agent tool execution (carrying tool name, call ID, and schema-validated arguments). The `agent` plugin passes `RuntimeEventsCapability` to Pydantic AI to emit `ModelRequesting` and `ToolCalling`. |
| `OperatorClient.consumers()`, `OperatorClient.retry(name)`, `OperatorClient.rewind(name, offset=0)` | Inspects attached consumers (`list[ConsumerStatus]`), retries set-aside entries (`RetryResult`), and rewinds a consumer to an offset. Unknown consumer names raise `UnknownConsumerError`. |

An external caller can also submit for a role that has an assigned actor. The engine accepts whichever message arrives first and rejects the second.

### Over HTTP

`runtime-routes` attaches these endpoints to the deployment's `RestApp` ([server.md](server.md) documents the application and authentication). Every endpoint requires a bearer token (or session cookie) bound to a single role from `POST /token`.

| Route | Purpose | Status codes |
|---|---|---|
| `GET /turns?limit=` | List actionable turns for the caller's role (`list[TurnResponse]`) | 200 |
| `GET /opening?seed=` | Get the opening turn to start an enactment (`TurnResponse`) | 200, 404 if the role cannot start one |
| `GET /record?keys=` | Get the caller's role record for an enactment (`keys` is a JSON object) | 200, 404 |
| `POST /messages` | Submit a filled template as the caller's role: `{"transaction": {...}, "seed": null}` (`SendResponse`) | See status table below |
| `GET /parked` | List parked turns (`list[ParkedTurnResponse]`). Requires `runtime.parked:read`. | 200, 403 |
| `POST /parked/release` | Release a parked turn for immediate re-dispatch: `{"role": ..., "keys": {...}}`. Requires `runtime.parked:write`. | 204, 404, 403 |
| `GET /consumers` | List attached log consumers, offsets, log end, and set-aside entries (`list[ConsumerResponse]`). Requires `runtime.consumers:read`. | 200, 403 |
| `POST /consumers/{name}/retry` | Retry a consumer's set-aside entries immediately (`RetryResponse`). Requires `runtime.consumers:write`. | 200, 404, 403 |
| `POST /consumers/{name}/rewind` | Rewind a consumer to replay from an offset: `{"offset": 0}`. Requires `runtime.consumers:write`. | 204, 404, 422, 403 |

`event-routes` is a separate plugin adding one endpoint:

| Route | Purpose | Status codes |
|---|---|---|
| `GET /events?from=&protocol=&keys=` | Stream log entries as Server-Sent Events from an offset, optionally filtered by protocol and enactment keys ("Streaming the log") | 200 (SSE stream), 401, 403, 422 |

Engine outcomes on `POST /messages` map directly to HTTP status codes:

| Engine outcome | HTTP status |
|---|---|
| `accepted` | 201, with the log offset of the recorded entry |
| `duplicate` | 200 (idempotent replay, such as a double click) |
| `refused`, `conflict` | 409, with the engine's diagnostic reasons (such as a concurrent second tab) |
| `malformed` | 422 |

**A filled template** supplies a value for each field listed in a turn template's `supply` array. Given the turn template:

```json
{"protocol": "sha256:8ad5…", "message": "Approve", "keys": {"returnId": "R-1"},
 "in": {"item": "Trail Runner shoes, size 44"}, "supply": ["decision", "label"]}
```

a client submits:

```json
{"transaction": {"protocol": "sha256:8ad5…", "message": "Approve", "keys": {"returnId": "R-1"},
                 "out": {"decision": "approved", "label": "RET-1"}}}
```

`protocol`, `message`, and `keys` are copied from the template, `out` contains each key from `supply`, and `in` is omitted. In Python, charter's `Engine.fill(template, {...})` constructs the transaction.

A token for a role that does not belong to any protocol in this runtime receives 403 (`UnauthorizedRoleError`). A message belonging to another role or another protocol receives 422. The route handlers add no policy of their own: they extract the caller's role from the token, delegate to the runtime, and map the result to an HTTP status code.

`examples/returns-desk/person.yml` is a patch over the returns-desk deployment file that replaces the `support` agent with a human caller. Verified manually on 2026-12-03 against Uvicorn: approving a return yielded 201, resubmitting the same approval yielded 200, submitting a conflicting rejection yielded 409, and the remaining function actors progressed the return to `support`'s next turn.

## Operator workflows

A turn that fails is retried according to the retry policy or parked in the log ([host.md](host.md)). When a turn is parked, the runtime logs `PARKED Refund/support {...}` at `ERROR` level and emits `TurnParked`.

```bash
python -m tinderbox.runtime parked desk.sqlite refund.protocol.json --state desk.state
python -m tinderbox.runtime release desk.sqlite refund.protocol.json Refund/support '{"returnId": "R-1"}' --state desk.state
```

If `--state` is passed, `parked` reads parked turns from the state file and `release` updates it in place. Without `--state`, the command scans the entire log, and a deployment using a state file catches up on its next startup.

**Use these CLI commands only on a stopped deployment;** while a deployment is running, use `POST /parked/release`. A log permits only one active host writer at a time: running `release` from the CLI while a runtime is active introduces a second writer and causes the running runtime to fail on its next write (`ConcurrentWriterError`). A turn released offline is dispatched when the deployment next starts.

### Streaming the log

Applications that treat the runtime as an event source can subscribe to a Server-Sent Events (SSE) stream without registering a persistent consumer. `event-routes` exposes one endpoint:

```
GET /events?from=latest            Authorization: Bearer ...

data: {"offset": 41, "entry": {"form": "host.entry/1", "kind": "sent", "role": "support", "message": {...}, "envelope": {"by": "alice"}}}
id: 41
```

| Aspect | Behavior |
|---|---|
| `from` | Starting cursor: a log offset, `earliest`, or `latest` (default if omitted). |
| `protocol` | Optional protocol filter: protocol name (for example, `Refund`) or content hash. |
| `keys` | Optional JSON object filter: only entries whose enactment keys match every key-value pair in the object are streamed. |
| Reconnection | Each SSE event sets `id` to the entry's log offset. A reconnecting browser sends `Last-Event-ID`, and the stream resumes immediately after that offset regardless of `from`. |
| Delivery | Replays existing entries from the starting offset, then streams new entries as they are appended until the deployment stops. |
| Visibility | Roles holding `runtime.log:read` receive every entry matching the filters. Other protocol roles receive only entries for messages they sent or received (no parked turns). Filters never widen role visibility. Any other role receives 403. |
| Invalid parameters | An offset outside the log, unknown `protocol`, or non-object `keys` returns 422 as a JSON error before opening the stream. A browser `EventSource` stops reconnecting on 422, preventing silent misalignment against a different log. |

**Clients track their own cursor; the server stores none.** This follows the log's design: "each store keeps its own offset and the log knows nothing about it".

| Client strategy | Delivery guarantee |
|---|---|
| Apply each entry, persist its offset, and reconnect from that offset | At-least-once |
| Reconnect from `latest` each time | At-most-once: entries appended while disconnected are missed. Suitable only as a refresh signal for a view that re-fetches full state. |

Reloading a browser page clears `EventSource`'s in-memory last `id`, so clients that must not miss entries should persist the offset themselves.

**One shared task tails the log for all readers (`tinderbox.runtime.Feed`).** Because log reads do not block, each stream reads directly from its own offset. Only waiting at the tail of the log blocks, and every caught-up reader waits at the same tail: one background task runs `log.wait()` in a worker thread and wakes all waiting readers on growth. No per-reader buffer is retained between reads, so a slow reader affects only itself.

```python
feed = Feed(runtime)                                   # EventRoutes creates and runs this task
feed.start("latest"); feed.after("41")                 # resolve initial or reconnection offset
async for entry in feed.follow(start, runtime.watching(role, scopes).can_see): ...
```

Verified manually on 2026-12-03 under Uvicorn with function actors for every role: one return initiated over HTTP delivered twelve events (offsets 0–11) to an operator stream and four events (its own messages) to `support`'s stream. Reconnecting with `Last-Event-ID: 11` yielded no duplicate events, `from=999` returned 422, and an unauthenticated request returned 401.

**Event notifications do not imply consumer catch-up.** The feed emits each entry as soon as it lands in the log. The bridge writes derived facts to the knowledge base asynchronously afterward ([decision 0001](contributing/decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md)), so a view that re-queries the knowledge base upon receiving an SSE event may observe stale data briefly. Views that require strict consistency with the event should read from the runtime (`GET /turns`, `GET /record`). Holding SSE events until a consumer passes an offset is not implemented: the `Consumer` protocol has no wait-for-offset operation.

**An SSE stream is not a `Consumer`.** The `Consumer` protocol below represents a long-lived component that projects the log into its own persistent store and maintains its own cursor. An SSE stream exists only for the lifetime of its HTTP connection and seeks by reconnecting with a different offset.

### Log consumers

A consumer tails the log by offset and derives downstream state from it. The bridge—which projects protocol message facts into the knowledge base—is the built-in consumer ([bridge.md](bridge.md)). Each consumer persists its own offset alongside its derived store; the log stores no consumer offsets and has no consumer groups. The terminology follows Kafka's manually assigned consumer model.

The runtime registers consumers by name behind a three-method protocol strictly for operator visibility and control; the runtime never drives consumers itself.

```python
class SetAsideEntry(Protocol):
    @property
    def offset(self) -> int: ...
    @property
    def error(self) -> str: ...
    @property
    def why(self) -> str: ...

class ConsumerPosition(Protocol):
    @property
    def offset(self) -> int: ...
    @property
    def set_aside(self) -> Sequence[SetAsideEntry]: ...

class Consumer(Protocol):
    async def position(self) -> ConsumerPosition: ...
    async def retry(self) -> list[int]: ...              # offsets successfully applied on retry
    async def rewind(self, offset: int = 0) -> None: ... # raises ValueError if offset is out of range

with runtime.attach("bridge", bridge): ...               # BridgePlugin attaches under its entry id
```

`OperatorClient.consumers()` returns `list[ConsumerStatus]` (with `SetAsideRecord` items), and `OperatorClient.retry()` returns `RetryResult`:

```json
[{"name": "bridge", "offset": 40, "end": 40,
  "set_aside": [{"offset": 17, "error": "NotFoundError", "why": "there is no Order 'O-9'"}]}]
```

| Field / action | Semantics |
|---|---|
| `offset`, `end` | The consumer is caught up when `offset == end`. Set-aside entries count as passed. |
| Retry | Re-attempts every set-aside entry immediately while the deployment runs. Startup also retries set-aside entries. |
| Rewind | Moves the consumer back to `offset` and replays every entry from there onward. Rewinding does not delete previously written data: facts no longer emitted by an updated mapping remain in the store. |

**Why `Consumer` lives in `tinderbox.runtime`.** HTTP routes live in `tinderbox.rest` and the bridge lives in `tinderbox.bridge`. Both are surfaces, and surfaces cannot import one another (`tests/test_components.py`). Because `BridgePlugin` already depends on `Runtime`, it attaches itself there, and `RuntimeRoutes` queries `Runtime`—just as it does for parked turns—without coupling `Runtime` to `KnowledgeService`.

**The dispatcher never waits for a consumer** ([decision 0001](contributing/decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md)). If future requirements demand delaying dispatch until a consumer reaches an offset, that gate would live here; it is not implemented.

## Rules

| Rule | Guarantee |
|---|---|
| RUNTIME-1 | The runtime registers every role of each protocol under its protocol-qualified name, and exposes `host` immediately on construction. Unknown roles raise `UnknownRoleError`; duplicate protocol names raise `DuplicateProtocolError`. With no explicit policy, model-actor errors are classified as transient or permanent under `RetryPolicy` defaults. |
| RUNTIME-2 | `assign()` binds an actor to a role for the duration of the context manager. Non-callables, unknown roles, and duplicate actors for the same role are rejected without altering existing assignments. Roles without an actor are never dispatched. |
| RUNTIME-3 | Assigned actors are dispatched as dictated by the log until `stop()` is called—covering both turns already enabled at startup and turns enabled by subsequent entries. Actors may be coroutine functions. Each message is sent once. |
| RUNTIME-4 | The runtime holds no private durable state: a new runtime constructed on the same log resumes from where the previous one stopped and runs to completion. An interrupted dispatch writes nothing and is dispatched again. |
| RUNTIME-5 | `stop()` waits for dispatches whose actors have already begun executing, and dispatches no further turns. Otherwise `run()` exits immediately—including while waiting on log growth or on a retry timer (in which case the failed turn is not parked). Calling `stop()` before `run()` begins causes `run()` to exit as soon as it starts. |
| RUNTIME-6 | Actors can be assigned and unassigned while the runtime is running. A newly assigned actor is dispatched immediately for every pending turn of its role; once unassigned, its role is no longer dispatched. If an actor assigned with a `fault` callback raises an error outside the retry policy, the runtime withdraws the actor, invokes `fault`, leaves the turn pending, and continues running. Calling `run()` while already running raises `AlreadyRunningError`. |
| RUNTIME-7 | A failed turn is retried according to the policy and then parked: recorded in the log, logged at `ERROR` level, and delivered to every `TurnParked` listener (which may be a coroutine function). A runtime starting on a log with an already-parked turn does not dispatch it and emits `TurnParked` again. Releasing a parked turn while stopped queues it for the next startup; releasing it while running dispatches it immediately. |
| RUNTIME-8 | An error outside the retry policy raised by an actor without a `fault` callback terminates `run()` and propagates to the caller. Nothing is written for that attempt, and the runtime can be started again. |
| RUNTIME-9 | Each dispatch passes through the subclass hook `on_dispatch`. By default, failed dispatches, engine-rejected transactions, and parked turns are logged with the protocol-qualified role name. |
| RUNTIME-10 | Offline CLI commands (`parked` and `release`) list parked turns with protocol-qualified role names and release a parked turn on a stopped deployment. Unparked turns, non-object JSON keys, unknown roles, and missing logs report clear errors. With `--state`, parked turns are read from and releases are written to the state file; a mismatched state file is rejected. |
| RUNTIME-11 | `compile` produces a protocol document combining charter's compiler output and verifier verdict, written beside the charter and loadable by deployments. Multi-protocol charters require `--protocol`. A protocol not proved safe within the state budget is rejected with the verifier's findings (`UnsafeProtocolError`) and writes nothing. |
| RUNTIME-12 | The runtime emits `DispatchFinished` after each dispatch and runs `Dispatching` as a waterfall around each actor invocation. A listener that calls `next()` unchanged alters nothing; one that passes a modified turn invokes the actor with that turn; one that skips `next()` suppresses the actor call and sends nothing; one that returns a transaction in place of `next()` submits that transaction. |
| RUNTIME-13 | `ModelRequesting` and `ToolCalling` run as waterfalls around an agent's LLM requests and tool executions via `RuntimeEventsCapability`. With no listeners, the agent behaves identically to having no capability. Listeners calling `next()` observe the turn, request or tool arguments, and return value; listeners passing modified requests or arguments execute with those changes; listeners skipping `next()` substitute their own response. |
| RUNTIME-14 | The runtime runs each dispatch in its own `asyncio` task. Dispatches for different enactments of the same role and for different roles in the same enactment execute concurrently. The runtime enforces no built-in concurrency limit. |
| RUNTIME-15 | A `Dispatching` listener that awaits delays only its own dispatch; all other dispatches proceed. |
| RUNTIME-16 | `stop()` stops accepting new turns, cancels every dispatch whose actor has not yet begun executing (`begun=False`), and waits for every dispatch whose actor is already executing (`begun=True`) to complete. Cancelled dispatches leave their turns pending. A dispatch counts as begun even if a `Dispatching` listener invokes `next()` from a child task it spawned. |
| RUNTIME-17 | An unhandled fault terminates `run()` and propagates. All other incomplete dispatches are cancelled and their turns remain pending. An exception raised by `on_dispatch` terminates `run()` in the same way. |
| RUNTIME-18 | `active_dispatches()` returns every active dispatch with its `role`, enactment `keys`, `attempt`, `since`, and `begun` flag, ordered by start time. |
| RUNTIME-19 | A transaction returned by an actor after its role's record has changed is validated by the engine like any other submission: if it is no longer enabled, the engine rejects it and the role is dispatched for the updated record. |
| OFFER-1 | `Toolsets.offer()` provides toolsets to the named roles for the duration of its context manager, in offer order. Duplicate role names in one offer receive the toolset once. An unknown role raises `UnknownRoleError` before mutating any role's offers. |
| ROLE-1 | `sqlite-log` provides `Log` backed by a SQLite file relative to the deployment root, creating and logging it if absent and closing it on unmount. Invalid log files are rejected. |
| ROLE-2 | `runtime` builds a `Runtime` from protocol documents resolved relative to the deployment root, applies `retry` settings, and runs `runtime.run` as its task. Protocol documents without a passing safety verdict are rejected at mount by charter's loader. |
| ROLE-3 | An actor plugin binds one role to its actor from mount until unmount. Unknown roles and duplicate actors for a role fail the actor plugin's mount; under `--strict`, nothing starts. Custom actor plugins subclass `RoleActor` with an `actor()` method and their own config class. |
| ROLE-4 | `function` resolves its callable from `module:name`. Missing targets, malformed import paths, and non-callables are rejected at mount. |
| ROLE-5 | A full deployment runs the returns-desk protocol to completion. If stopped while an actor is executing, the dispatch receives the grace period before cancellation, and `run()` finishes before any plugin unmounts. Restarted on the same log, it resumes and sends each message once. Started a third time, it sends nothing. |
| ROLE-6 | `agent` configures an `AgentActor` from its config fields. On each turn it receives all toolsets offered to its role at turn start—including toolsets offered by plugins listed after it or added while it is mounted. With no offers, it receives no tools. Its model connects to the configured endpoint using the API key from `key_env`; an unset `key_env` fails mount, and under `--strict` nothing starts. |
| ROLE-7 | `decision` configures a `DecisionActor` with its `ontology`, `threshold`, `settings`, and model endpoint. |
| ROLE-8 | All plugins are discovered via entry points, and the kernel plans their mount order from declared `needs` and `provides`. |
| ROLE-9 | `sqlite-state` provides `StateStore` backed by a SQLite file relative to the deployment root, creating and logging it if absent and closing it on unmount. Restarts find the state synced with the log; if the state file is deleted while stopped, the next startup rebuilds it from the log. A state file that does not match the log fails the `runtime` plugin's mount (under `--strict`, nothing starts); a corrupt state file is rejected. `memory-state` stores rows in memory. |
| ROLE-10 | Under the kernel, the runtime emits events on the kernel's `Events` bus, allowing any plugin to subscribe via `ctx.on` until unmount regardless of plugin entry order. |
| ROLE-11 | `agent` attaches `RuntimeEventsCapability` to its actor so `ModelRequesting` and `ToolCalling` fire on the kernel's event bus, enabling plugins to wrap agent model calls and tool executions. |
| ROLE-12 | Two plugin groups can each run their own protocols with isolated log, state, and runtime instances in their own directories ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Groups"). Each runtime emits events within its group, and a top-level listener observes both. |
| ROLE-13 | Actor plugins can be added, replaced, and removed while the runtime is running without remounting the runtime. An unclassified exception from an actor faults only its own plugin: the kernel marks that plugin `failed`, the runtime and all other plugins keep running, nothing is parked, and the turn is dispatched once the role has an actor again. |
| ACT-1 | Any role belonging to a protocol in the runtime can act via `acting()`. Any other name—such as an operator role, an unqualified role name, or a role from an unloaded protocol—raises `UnauthorizedRoleError`. |
| ACT-2 | A role sees its own actionable turns ordered oldest enactment first up to `limit`, its opening turn if it can initiate an enactment, and its record for any enactment. |
| ACT-3 | Submitting a message as a role returns the engine's outcome (`accepted`, `duplicate`, `refused`, `conflict`, `malformed`). Accepted entries record the sender in their envelope. Messages belonging to another role or protocol raise an error. Nothing is written unless accepted. |
| ACT-4 | Listing parked turns requires `runtime.parked:read`, and releasing one requires `runtime.parked:write`; neither implies the other, and neither is granted by entity-type scopes, `*:read`/`*:write`, or other runtime nouns. Missing scopes raise `PermissionDeniedError`. Parked turns carry protocol-qualified role names; releasing while running dispatches immediately. Releasing an unparked turn returns `False`; an unknown role raises `UnknownRoleError`. |
| ACT-5 | Humans and automated actors participate seamlessly in the same enactment: human submissions become ordinary log entries that trigger downstream role dispatches. |
| TURN-1 | Over HTTP, a caller lists actionable turns for the token's role: protocol-qualified role name, protocol hash, enactment keys, templates, and record (`TurnResponse`). Missing tokens return 401; tokens for roles not in the runtime return 403. |
| TURN-2 | `POST /messages` submits a filled template as the caller's role and maps the engine outcome to HTTP status codes: 201 (accepted), 200 (duplicate), 409 (refused/conflict with reasons), 422 (malformed). Accepted entries record the sender and advance the runtime. |
| TURN-3 | A role initiates an enactment via `GET /opening` and `POST /messages`, and retrieves its enactment record via `GET /record?keys=`. Missing opening turns or records return 404; non-object JSON `keys` return 422. |
| TURN-4 | Callers with the required runtime scopes list parked turns and release them while the deployment runs, triggering immediate re-dispatch. Protocol roles may hold these scopes. Scopes are queried from the gate on every request, so revocations take effect immediately. Missing scopes return 403 (`PermissionDeniedError`); unparked turns and unknown roles return 404. |
| TURN-5 | The OpenAPI schema accurately documents the API: every route except sign-in requires authentication, every request and response body is a named Pydantic model, and all status codes for `POST /messages` are declared. A deployment exposes only the routes of the plugins it configures. |
| TURN-6 | Plugin wiring: `rest` authenticates via the deployment's `Identity` and routes delegate to the shared `Runtime` until unmounted. `rest` requires `Identity` and `Gate`; `runtime-routes` requires `RestApp` and `Runtime`. Duplicate identities are rejected; routes missing their backing service fail with a named error (`MissingServiceError`). |
| TURN-7 | Enactments of protocols with external parameters start with a `seed`: `GET /opening?seed=` returns the opening turn and `POST /messages` submits with `seed`, which is stored on the entry. Omitting a required seed is rejected by the engine. |
| CONSUMER-1 | `attach()` registers a log consumer by name until exit, preserving attachment order. Duplicate names raise `DuplicateConsumerError` without disturbing existing consumers; unknown names raise `UnknownConsumerError`. The runtime does not drive consumers itself. |
| CONSUMER-2 | Callers holding `runtime.consumers:read`—and no one else—can list every consumer with its name, next offset, current log end, and set-aside entries (offset, exception name, and message). |
| CONSUMER-3 | Callers holding `runtime.consumers:write` can retry a consumer (returning newly applied offsets and updated remaining set-aside entries) and rewind a consumer to an offset (default `0`), causing it to replay from there. Out-of-range offsets raise the consumer's `ValueError` without moving the cursor; unknown consumer names raise `UnknownConsumerError`. Read-only callers cannot trigger retry or rewind. |
| CONSUMER-4 | Over HTTP, operators inspect the bridge as a consumer named by its plugin entry ID. Entries rejected by the knowledge service appear as set aside; retrying after fixing the issue applies them and reports the applied offsets. Rewinding while running recreates deleted derived facts without altering unrelated data. Missing scopes return 403, missing tokens return 401, unknown consumer names return 404, and out-of-range offsets return 422. The knowledge server's gate resolves scopes and registers runtime nouns; revocations apply on the next request. All routes require authentication and use named Pydantic models. |
| EVENT-1 | `Feed.start()` accepts an integer offset, decimal digit string, `earliest`, or `latest` (including `log.end()`). `Feed.after()` resumes after a reader's last received offset string. Out-of-range offsets or invalid cursor strings raise `ValueError`. |
| EVENT-2 | Each follower of `Feed` receives every visible entry from its starting offset once and in order across batches, then streams live entries as they arrive. Reconnecting after the last received offset misses nothing; reconnecting at `latest` misses entries added while disconnected. One follower disconnecting does not affect others. |
| EVENT-3 | Roles holding `runtime.log:read` see every log entry regardless of whether they belong to a protocol; no other scope grants this. Without `runtime.log:read`, a protocol role sees only entries for messages it sent or received in its protocol (no other roles, no parked turns), and each message entry is visible to exactly one role. Roles with neither see nothing (`UnauthorizedRoleError`). |
| EVENT-4 | A single background task tails the log for all readers: forty concurrent readers at the tail consume no extra threads. `stop()` terminates every active follower immediately and ends `run()` within `idle` seconds. A stopped feed yields nothing and can be started again. Followers that start before `run()` begins are woken when `run()` starts. |
| EVENT-5 | Over HTTP, `GET /events` streams log entries as SSE from the requested offset: one event per entry, with `id` set to the offset and `data` holding the JSON entry, replaying existing entries before tailing new ones. Omitting `from` starts at `latest`. `Last-Event-ID` takes precedence over `from` and resumes after that offset. |
| EVENT-6 | A role's token receives only its own message entries, leaving gaps at other offsets. Missing tokens return 401; roles outside any protocol lacking `runtime.log:read` return 403; invalid starting offsets return 422 as a JSON error before opening any stream. The OpenAPI schema documents the query parameters and SSE item schema. |
| EVENT-7 | `event-routes` requires `Runtime` and `RestApp`, shares the log `Feed`, and registers `GET /events` until unmounted. Stopping a deployment terminates open SSE streams immediately via `AppClosing` without waiting out Uvicorn's shutdown grace. |
| EVENT-8 | Optional `protocol` (protocol name or content hash) and `keys` (JSON object) query parameters filter `GET /events` server-side alongside role visibility; unknown protocols or invalid `keys` return 422 as JSON before opening the stream. |

[tools.md](tools.md) defines TOOL-9 and TOOL-10 for `knowledge-tools` and the returns-desk deployment, and [plugins.md](plugins.md) summarizes the kernel changes.

## Deviations from the initial design

| Initial design | Built implementation | Rationale |
|---|---|---|
| One kernel change: stop tasks before unmounting plugins. | That change plus three additions: `ctx.ready`, reading config types through generic base classes, and `member("module:name")` for arbitrary callables. | `ready` supports late toolset discovery (mirroring Cordis's `ready` event). Generic base-class config resolution fixed `RoleActor` subclasses without their own config type. |
| Releasing parked turns requires stopping the kernel; no CLI command was specified. | Added `python -m tinderbox.runtime parked` and `release` for stopped deployments. | Without CLI commands, operators could not release parked turns for a stopped deployment file. |
| No mount-time validation of roles configured on `knowledge-tools`. | `KnowledgeToolsPlugin` queries `KnowledgeService` for each configured role's scopes at mount. | A role unregistered in the gate would fail on every tool call; failing at mount catches misconfiguration immediately. |
| No logging behavior specified. | `python -m firebox run` outputs plugin log lines from `--log` up (`info` by default). | Running protocol deployments should report sent messages and failures out of the box. |

## Live model run

Executed manually on 2026-12-03 against a local model endpoint (automated tests never call live model endpoints). Ran `examples/returns-desk/tinderbox.yml` with a machine-local patch specifying the endpoint, log, and knowledge base after seeding with `python deployment.py kb --returns 4`.

| Metric | Observation |
|---|---|
| Returns | 4 returns processed to completion; the run finished cleanly with exit code 0 |
| Model requests | 40 requests across 7 `support` turns |
| Log entries | 42 entries written |
| Worn item | Rejected, citing the return policy |
| Refund over 200.00 | Escalated to `finance` using the order price read from the knowledge base |
| Tools used by `support` | Knowledge tools offered by `knowledge-tools` without being listed on the `agent` entry |

This was a single manual run against one model. Stopping mid-dispatch and resuming was not tested manually against a live model; ROLE-5 verifies stop-and-resume behavior with function actors.

## Design choices

| Choice | Rationale and trade-off |
|---|---|
| **Cancel dispatches waiting in `Dispatching` on `stop()`.** | Waiting dispatches are typically queued on concurrency slots; letting them wait would stall shutdown until the kernel's grace expired. Trade-off: any pre-`next()` work done by a listener is interrupted. |
| **Do not cancel dispatches that have already entered `ENDED` after a fault.** | Their message is already committed to the log and only `DispatchFinished` notifications remain, ensuring trajectory recorders close those runs cleanly. Trade-off: shutdown waits briefly for telemetry listeners. |
| **Keep `active_dispatches()` on `Runtime` with no HTTP route.** | The runtime owns the dispatch tasks; deployments needing an HTTP inspection endpoint can expose one directly. |
| **Register every role of every protocol on one host.** | There is no inter-host transport yet, so all inter-role messages deliver locally. Trade-off: a deployment cannot split roles of one protocol across separate hosts. |
| **Make the log a standalone plugin providing `Log`.** | Swapping log backends becomes swapping one plugin, and consumers like the bridge share the same `Log`. Trade-off: one extra entry in the deployment file. |
| **Create the log file automatically if absent.** | First startup of a fresh deployment has no log file yet. Trade-off: a mistyped path silently initializes an empty log and logs an info message. |
| **Offer tools to roles via `Toolsets` rather than listing tools on agent entries.** | Tool-providing plugins need no coupling to agent entries. Trade-off: inspecting an agent's available tools requires checking all tool-offering entries for its role. |
| **Configure the model inline on each actor entry.** | Avoids introducing a separate model registry. Trade-off: multiple agents sharing one endpoint repeat three config lines. |
| **Interrupt idle waits on `stop()` while letting executing actors finish.** | Waiting writes nothing and needs no grace; an actor nearly finished producing a message should not be aborted unnecessarily. Trade-off: the runtime wraps each actor to track its `WAITING`/`WORKING`/`ENDED` stage. |
| **Allow a background `log.wait()` thread to exit on its own after `stop()`.** | The dispatcher polls the log in a worker thread that cannot be forcefully killed; it times out within `idle` seconds and discards its result. Trade-off: process exit can take up to `idle` seconds. |
| **Withdraw actors dynamically from the live dispatcher on unmount.** | Exiting `assign()` calls `dispatcher.unassign()`, stopping future dispatches for that role immediately while allowing any already-executing dispatch to finish cleanly. |
| **Treat unclassified actor errors without a `fault` callback as fatal to `run()`.** | Follows the dispatcher's fail-loud rule for program bugs. Under the kernel, `ProtocolRuntime`'s task fails and the plugin becomes `failed`; with `--strict` (Tinderbox's default; [plugins.md](plugins.md)) or a supervisor configured with `give_up: stop`, the deployment exits with that error. Without either, other plugins keep running. |
| **Have CLI operator commands open the log directly.** | Intended strictly for stopped deployments. Trade-off: running `release` against a live deployment triggers `ConcurrentWriterError` in the running runtime; only documentation warns against it. |
| **Treat a protocol-role token as full authority to act as that role, with no extra scopes.** | A principal bound to a role acts directly as that role without redundant per-role submission scopes. Trade-off: read-only access to a role's turns cannot be separated from sending messages as that role. |
| **Authorize operational actions via gate scopes passed as data** (2026-12-04; previously configured as an operator list on `runtime`). | `OperatorClient` enforces `Scopes` while the HTTP surface queries `Gate`, keeping `Runtime` and `Gate` decoupled and making grant changes take effect immediately. Trade-off: every deployment with `rest` requires a gate (standalone or from `knowledge-server`). |
| **Keep role and operator authorization rules in `tinderbox.runtime`.** | Keeps HTTP routes thin and policy-free, matching `knowledge-routes`. |
| **Expose JSON APIs only, with no bundled UI.** | See "Known limits". |
| **Make the state store a standalone plugin.** | Exposing `StateStore` as its own plugin allows swapping state backends by swapping one deployment entry rather than coupling storage configuration to `runtime`. Trade-off: every deployment must configure either `sqlite-state` or `memory-state`. |
| **Host the `Consumer` protocol on `Runtime` so `BridgePlugin` attaches there.** | `tinderbox.rest` and `tinderbox.bridge` are sibling surfaces that must not import each other; alternatives required either routes inside `bridge` or `rest` importing `bridge`. Trade-off: `Runtime` carries an extra registry shaped by the single built-in consumer. |
| **Name each attached consumer by its plugin entry ID.** | Matches what the operator wrote in `tinderbox.yml`; the bridge's mark name (`host-log`) identifies the log rather than the consumer instance. Trade-off: renaming the entry changes the consumer's operator-facing name. |
| **Require an explicit `offset` in `POST /consumers/{name}/rewind`.** | Prevents an empty request body from accidentally replaying the entire log. `OperatorClient.rewind()` still defaults `offset` to `0` in Python. |
| **Ship `event-routes` as a separate plugin.** | Deployments that do not need SSE omit it, and deployments with custom feed behavior can override `EventRoutes.feed()`. Trade-off: one extra entry in the deployment file. |
| **Stream directly from the log without waiting for consumers.** | Keeps SSE streaming decoupled from downstream consumers instead of introducing consumer-barrier parameters such as `?behind=bridge` (see "Event notifications do not imply consumer catch-up"). |
| **Filter streams by `runtime.log:read` vs. protocol role.** | Preserves the runtime's isolation invariant that a protocol role sees only its own records. Trade-off: role-scoped streams have gaps in offsets, revealing that other entries exist. |
| **Filter `/events` server-side by `protocol` and enactment `keys`, not arbitrary predicates.** | Allows clients to subscribe to one enactment without transferring the entire log while keeping stream filtering simple and index-free. Filtering runs on the server before serialization and never bypasses role visibility. |
| **Emit `AppClosing` before Uvicorn stops.** | Open SSE streams never finish on their own and would stall Uvicorn for its full shutdown grace. `WebServer.stop()` emits `AppClosing` so `EventRoutes` and `TrajectoryRoutes` stop their feeds immediately. Trade-off: alternative servers must also emit `AppClosing`. |
| **Declare the SSE item schema explicitly in `rest/events.py`.** | FastAPI infers SSE item schemas automatically only when events have no `id`. Trade-off: a small manual schema wrapper built from `EntryEvent.model_json_schema()` keeps them in sync. |
| **Keep loading protocols into the gate as an explicit operator command.** | `Runtime` and `KnowledgeService` remain decoupled. Trade-off: deployments using both specify the protocol document in `tinderbox.yml` and also load it via `python -m tinderbox.service load`. |

## Known limits

- **No built-in concurrency limit on active dispatches.** Starting on a log with a thousand pending turns spawns a thousand tasks unless the `concurrency-limits` plugin is configured (`max_concurrent` and per-role limits; [limits.md](limits.md)).
- **Single event loop, single process.** A synchronous actor that performs CPU-bound or blocking I/O work stalls every other active dispatch for its duration.
- **Browser `EventSource` cannot send `Authorization` headers.** In deployments with the `session` plugin, `EventSource` authenticates via the session cookie ([server.md](server.md), "Browser clients", SESSION-2). Without `session`, clients must stream via `fetch` or a backend proxy holding the bearer token.
- **SSE events can arrive before the bridge updates the knowledge base.** See "Event notifications do not imply consumer catch-up".
- **Catch-up reads run on the event loop in batches of 100 entries,** yielding control between batches. SQLite reads are fast, but a slow log backend would block the loop during each batch read.
- **Open streams outlive token expiry and role revocation.** Authorization is checked when the SSE connection opens; unbinding a role or token expiration does not close an already-open stream.
- **No offline CLI for log consumers.** Startup automatically retries set-aside entries, whereas rewinding a consumer requires the deployment to be running.
- **Rewinding a consumer does not delete stale derived facts.** Entries are re-applied in order, but facts no longer produced by a modified mapping stay in the knowledge base.
- **No bundled web UI.** Tinderbox exposes JSON routes only. Browser frontends authenticate via `session` ([server.md](server.md), "Browser clients"); `tinderbox.actors.form` builds turn form descriptions.
- **No read-only scope for a protocol role's own turns.** Authenticating as a protocol role grants both reading turns and submitting messages; runtime scopes govern operator endpoints only.
- **`GET /turns` loads all enabled turns for the role before slicing to `limit`.** The limit is not pushed down to the state store.
- **One active version per protocol name.** Configuring two versions raises `DuplicateProtocolError`. Earlier versions run only as draining versions: the host recovers them from the log or the state store, their in-flight enactments continue, and `RoleClient.opening()` starts new enactments on the active version only ([host.md](host.md)). The host does not migrate an enactment to another version, and it rejects a log that contains entries of a protocol whose name is not configured.
- **All roles run on one host.** See the fourth design choice above.
- **Starting enactments is deployment-specific.** The returns-desk example supplies its own plugin (`deployment.Returns`) to initiate returns.
- **Logging output from `firebox run` is not covered by automated tests.** Under `pytest`, logging is already configured, so the CLI leaves logging setup untouched.
- **At `INFO` log level, the HTTP client logs every model request** including the endpoint URL. Running with `--log warning` suppresses those lines along with sent-message info logs.
- **No generic plugin for arbitrary Python function toolsets.** Custom function tools must be supplied in Python by subclassing `AgentRole`.
- **Python resolves deployment-local module names from the current working directory, not from the directory of the root deployment file.** `desk:carrier` works only when Python's import path includes `desk.py`, which is why examples are run from their own directories; file paths in config fields resolve against the deployment file's directory and do not have this restriction.
