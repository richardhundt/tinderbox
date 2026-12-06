# Trajectories

Trajectories store what an agent did inside a turn alongside the durable log: every prompt, reasoning trace, tool call, tool result, and engine refusal, persisted as AG-UI events keyed by the turn. The decision to keep trajectories separate from the host log is recorded in [record 0002](contributing/decisions/0002-a-trajectory-is-not-in-the-log.md).

## Purpose

A task's history has two distinct parts:

| Aspect | Protocol record | Agent trajectory |
|---|---|---|
| Contents | Inter-role messages, plus parked and released turn entries | Internal agent activity during a turn before sending a message: system and user prompts, tool calls with arguments and results, model text and reasoning, and decisions rejected by the engine |
| Storage | The host log ([host.md](host.md)) | The trajectory store |
| Protocol impact | Authoritative: defines protocol state and drives all decisions | None |

Following `knap`'s use of AG-UI events to capture tool calls and intermediate outputs, trajectories expose live and historical agent activity. Without them, a UI showing a task can only display "with the worker" for the entire duration of an agent's work—four minutes and eleven model requests in a manual run.

**Trajectories are telemetry, not event sourcing.** Accordingly:

- No component reads trajectories to make protocol decisions: no record, turn, fact, or scope depends on them.
- Storage or listener failures never fail a turn (`TRAJ-9`).
- Completed runs can be pruned, and the trajectory file can be deleted while the deployment is stopped. Deleting it loses only how a message was produced, never what was sent.
- By default, runs are retained indefinitely unless a retention period is configured, supporting future use as episodic memory.

## Turns, runs, and events

| Concept | Definition | Identifier |
|---|---|---|
| **Turn** (`TurnName`) | One role's turn in one enactment | Protocol content hash, local role name, and enactment entry-key values (matching host log entries and parked turns) |
| **Run** (`Run`) | One dispatch attempt for a turn; retrying a failed turn creates a new run | Monotonic run ID assigned by the store, never reused |
| **Event** (`StoredEvent`) | One JSON-serialized AG-UI event | Monotonic sequence number (`place`) across all events in the store, never reused |

Each run begins with `RUN_STARTED` and ends with `RUN_FINISHED` or `RUN_ERROR`; the store synthesizes these three lifecycle events. The agent actor emits the intermediate events:

| AG-UI event | When emitted |
|---|---|
| `STEP_STARTED`, `STEP_FINISHED` | When a turn step (`work` or `decide`) starts and finishes, regardless of how it terminates |
| `TEXT_MESSAGE_START`, `_CONTENT`, `_END` | One complete message: `system` for step instructions, `user` for the prompt, `assistant` for the model's output. The final `assistant` message is the decision transaction as JSON. |
| `REASONING_START`, `REASONING_MESSAGE_START`, `_CONTENT`, `_END`, `REASONING_END` | Model reasoning emitted before an answer, if the model provides thinking parts |
| `TOOL_CALL_START`, `_ARGS`, `_END` | Each tool invocation with its complete arguments |
| `TOOL_CALL_RESULT` | The tool's return value or error feedback |
| `CUSTOM` (`name: "refused"`) | A candidate decision rejected by the engine; `value.why` holds the feedback sent back to the model |

**No token-by-token streaming.** Each text message is emitted as a start/content/end triplet to conform to AG-UI's schema, with the full text in `_CONTENT`. The actor drives Pydantic AI step by step rather than subscribing to Pydantic AI's streaming event API, because streaming would force streaming requests against every model endpoint ([actors.md](actors.md), `AGENT-15`).

**Correlating runs with the log.** When a dispatch completes, the runtime emits `DispatchFinished` and the recorder closes the open run with its outcome:

```json
{"type": "RUN_FINISHED", "threadId": "sha256:3917…/worker/{\"taskId\":\"T-1\"}", "runId": "7",
 "result": {"cause": 1, "attempt": 1, "offset": 2, "message": "Patch1"}}
```

| Field | Description |
|---|---|
| `cause` | Log offset of the entry that triggered the turn, or `null` for turns already enabled at startup or released by an operator. Matches the sent message's envelope. |
| `attempt` | 1-based dispatch attempt number (greater than 1 on retries). |
| `offset`, `message` | Log offset and message name of an accepted send. |
| `refused` | Present instead of `message` if the engine rejected the actor's transaction; contains the engine's rejection outcome. |
| `error`, `why`, `retry_after` | Present on a failed dispatch, which closes the run with `RUN_ERROR`: `code` is the exception class name (`error`), `message` is the exception text (`why`), and `metadata` carries the remaining fields (`cause`, `attempt`, and `retry_after`—seconds until the next retry, or `null` if parked or faulted). |

Any run left open when a deployment stopped is closed on the next startup as `RUN_ERROR` with `code: "Cut"` (`CUT`, `TRAJ-4`).

## Plugin configuration

```yaml
- id: trajectory
  name: trajectory
  config:
    file: desk.trajectories          # created automatically if absent
    roles: [Refund/support]          # omitted: records all agent-backed roles
    max_result_chars: 4000           # maximum characters retained per tool result; omitted: keep full result
    retention: {days: 30}            # omitted: retain indefinitely
- id: trajectories
  name: trajectory-routes            # mounts GET /trajectories and GET /trajectories/events
```

| Plugin name | Class | Needs | Provides |
|---|---|---|---|
| `trajectory` | `tinderbox.runtime.TrajectoryFile` | `Runtime` | `Recorder` |
| `trajectory-routes` | `tinderbox.rest.TrajectoryRoutes` | `Recorder`, `RestApp` | None |

A deployment without `trajectory` records nothing and runs its agents unchanged. If `retention.days` is configured, completed runs older than that window are pruned on startup and after each finished run; open runs are never pruned.

## HTTP API

| Route | Behavior | Responses |
|---|---|---|
| `GET /trajectories?role=&keys=` | Returns all runs of a turn in chronological order, each with its events. `role` is protocol-qualified (e.g., `Refund/support`); `keys` is a JSON object of enactment entry keys. | `200`; `404` for an unknown role; `422` for malformed parameters |
| `GET /trajectories/events?from=&role=&keys=` | Streams recorded and live events as Server-Sent Events (SSE) starting from sequence number `from` (`earliest`, `latest` [default], or an integer `place`). When both `role` and `keys` are given, filters to that turn. Each SSE `id` is the event's `place`; reconnecting clients resume after it via `Last-Event-ID`. | `200` (`text/event-stream`); `422` for invalid cursors or partial turn filters |

Both routes require **`trajectory.events:read`** and return `403` (`PermissionDeniedError`) otherwise. Because trajectory events can contain tool outputs fetched under an agent's scopes, this permission is as sensitive as `runtime.log:read`.

```
GET /trajectories/events?from=41

data: {"place": 41, "run": 7, "at": 1764843000.2,
       "turn": {"protocol": "sha256:3917…", "role": "worker", "keys": {"taskId": "T-1"}},
       "event": {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "knowledge_search"}}
id: 41
```

**Frontend pattern.** A UI fetches historical runs for a turn via `GET /trajectories`, then subscribes to `GET /trajectories/events` starting after the last `place` it received. Sequence numbers belonging to pruned runs are skipped automatically.

## Classes and extension points

| Symbol | Module | Role |
|---|---|---|
| `TurnName`, `Run`, `StoredEvent`, `CUT` | `tinderbox.trajectory` | Canonical turn identifier, run container, single persisted event (with wire sequence field `place`), and `"Cut"` error code for interrupted runs. |
| `Trajectories`, `SqliteTrajectories`, `InvalidTrajectoryStoreError` | `tinderbox.trajectory` | Storage port, single-file SQLite implementation, and error raised when opening a file that is not a valid trajectory store. Component layer: imports no other Tinderbox package. |
| `Observe`, `AgUi` | `tinderbox.actors` | Callback type invoked by an agent actor with `(turn, event)`, and translator producing AG-UI events from Pydantic AI messages (one method per event category for subclassing). |
| `AgentEvent`, `DispatchFinished`, `Runtime.emit_agent_event` | `tinderbox.runtime` | Two `Told` events emitted on the runtime's event bus ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Events"): per-step agent activity and completed dispatch outcomes. `Runtime.emit_agent_event` fires `AgentEvent` and is passed as the agent actor's `observe` callback. |
| `Recorder` | `tinderbox.runtime` | Subscribes `on_agent_event` to `AgentEvent` and `on_dispatch_finished` to `DispatchFinished`, persists to a `Trajectories` store, prunes expired runs according to `retention`, truncates tool outputs to `max_result_chars`, and fans out live events to followers. Subclass hooks: `should_record(protocol, role)`, `truncate_event(event)`, `build_outcome(result)`. |

```python
recorder = Recorder(runtime, SqliteTrajectories.create("desk.trajectories"), retention=timedelta(days=30))
with recorder.listening(runtime.events):
    await runtime.run()
recorder.runs("Refund/support", {"returnId": "R-1"})
```

## Rules

`tests/trajectory/test_trajectory.py` verifies the trajectory store and recorder rules (`TRAJ-1` to `TRAJ-13`).

| Rule | Guarantee |
|---|---|
| TRAJ-1 | The first event for a turn with no open run creates a new run starting with `RUN_STARTED` (with the turn as `threadId` and the run ID as `runId`). Each stored event receives a monotonic sequence number (`place`), and reads start from a given `place` onward. |
| TRAJ-2 | Dispatch completion closes the turn's open run with `RUN_FINISHED` (carrying the outcome) or `RUN_ERROR` (carrying `code` and `message`). If the turn has no open run, finishing is a no-op and writes nothing. |
| TRAJ-3 | `runs()` returns all runs of a turn in chronological order, each with its events and none from other turns. Re-dispatching a turn creates a new run. Entry keys identify the same turn regardless of key order. |
| TRAJ-4 | `cut()` closes every run left open as interrupted (`CUT`), and the turn's next dispatch opens a new run. |
| TRAJ-5 | `prune(before)` deletes every run that ended before `before` along with all its events, leaving open runs untouched. Sequence numbers (`place`) and run IDs are never reused. |
| TRAJ-6 | Creating and opening a SQLite trajectory store are separate operations (`create` fails if the file exists; `open` fails if the file is missing or raises `InvalidTrajectoryStoreError` if the file is not a valid trajectory store). |
| TRAJ-7 | Agent activity is recorded under its turn, and the run ends with the causing entry offset, attempt number, and sent message offset. Plain function actors emit no `AgentEvent` and create no run. |
| TRAJ-8 | A failed dispatch closes its open run as `RUN_ERROR` with `retry_after`; the subsequent retry (or a dispatch after operator release) creates a new run. |
| TRAJ-9 | A failing telemetry listener never fails the turn: the exception is logged to the application logger, and all other listeners are still notified. |
| TRAJ-10 | `Recorder` records only configured `roles`, truncates `TOOL_CALL_RESULT` content to at most `max_result_chars`, and prunes runs older than `retention`; if omitted, it records all roles, keeps full tool outputs, and retains runs indefinitely. Waiting followers wake immediately when an event is stored. |
| TRAJ-11 | `TrajectoryFile` manages a trajectory file beside the log, closes runs left open by a prior stopped process on mount, and closes the store on unmount. Configuring an unknown role fails the mount (under a strict start, nothing starts). |
| TRAJ-12 | `GET /trajectories` returns the runs of a turn to callers holding `trajectory.events:read` and returns `403` otherwise. `TrajectoryRoutes` registers the `trajectory.events` noun with the gate. |
| TRAJ-13 | `GET /trajectories/events` streams events from the requested `place` onward (optionally filtered to one turn); `Last-Event-ID` resumes after that `place`; requesting a `place` past the store's end returns `422` before starting the stream; open streams terminate cleanly when the deployment stops. |

`AGENT-15`, specifying what the agent actor emits via `Observe`, is documented in [actors.md](actors.md).

## Manual run against a model

Tested manually on 2026-12-04 with Kindling's worker agent against a local model endpoint (automated tests never call real model endpoints). One task, one pass:

| Metric | Observation |
|---|---|
| Duration and calls | 135 seconds, 11 model requests |
| Events stored | 116 events: 10 tool calls with arguments and results, 11 reasoning blocks, both steps (`work` and `decide`), system/user prompts, and the final decision |
| Live visibility | One tool call visible every 12–20 seconds when polling `GET /trajectories` every 2 seconds |
| Final event | `RUN_FINISHED` with `{"cause": 1, "attempt": 1, "offset": 2, "message": "Patch1"}`, matching log entry offset 2 (`Patch1`, envelope `{"cause": 1}`) |
| Tool output size | Up to 34,000 characters for a single search result, motivating `max_result_chars` |
| Access control | Reviewer without `trajectory.events:read` received `403` |

## Design choices

| Choice | Rationale and trade-off |
|---|---|
| **Use AG-UI events as the wire format.** | Matches what `knap`'s frontend consumes and provides a standard schema for agent execution traces. *Trade-off:* adds the `ag-ui-protocol` dependency (MIT, Pydantic-only) and encodes each text message as three events. |
| **Step through Pydantic AI runs instead of subscribing to its event stream.** | Subscribing to Pydantic AI's event stream forces streaming model requests on every endpoint, which breaks non-streaming test `FunctionModel`s. Stepping emits complete model responses and tool results as each step completes. *Trade-off:* no token-by-token streaming, and `AgUi` builds events directly instead of using Pydantic AI's AG-UI adapter. |
| **Subscribe `Recorder` to runtime `AgentEvent` and `DispatchFinished` events.** | Earlier designs used a dedicated `Observers` port or `Runtime.observe`. With firebox events (2026-12-04), `ctx.on(AgentEvent, ...)` and `ctx.on(DispatchFinished, ...)` let any plugin observe the same stream. |
| **Open a run on the first `AgentEvent` and close it on `DispatchFinished`.** | The actor does not know its dispatch attempt metadata, whereas the dispatcher does. Because single-flight dispatch allows at most one active dispatch per turn, both events naturally correlate on the turn's open run. |
| **Embed the dispatch outcome in the run's terminal event.** | Clients can correlate a trajectory run directly to its log entry without a separate lookup. |
| **Store full tool outputs unless `max_result_chars` is set.** | Preserves complete tool outputs by default for potential episodic-memory use. *Trade-off:* a 34,000-character search output is stored verbatim unless capped. |
| **Use `PRAGMA synchronous = NORMAL` instead of per-commit fsync.** | Crash loss affects only telemetry; the authoritative protocol log remains fully fsynced. |
| **Use a single scope (`trajectory.events:read`) for all trajectory reads.** | Finer-grained scopes (by role or project) have no consumer yet. |

## Known limits

- **Cannot be rebuilt from the log.** By design ([record 0002](contributing/decisions/0002-a-trajectory-is-not-in-the-log.md)); this decision would be revisited only if a protocol feature needed to make decisions from trajectories.
- **Only agent actors emit trajectory events automatically.** Decision actors and plain function actors produce no runs unless custom code invokes `Runtime.emit_agent_event` or fires `AgentEvent`.
- **Synchronous SQLite writes sit in the turn path.** Each event is written to SQLite (roughly 1 ms) before the next model request. A slow store slows the agent, though a failing store never fails the turn.
- **Agents do not yet query their own trajectories.** Using trajectories as episodic memory requires a dedicated tool and scopes; even then, reading past trajectories can only inform an agent's choice of message, never alter protocol-enabled moves.
- **No token or cost accounting.** AG-UI events do not currently carry token usage metadata from Tinderbox.
- **Single-writer process.** Followers in other processes are not woken by in-process event pulses.
- **Time-based retention only.** Pruning supports age thresholds only, not maximum storage size or run count.
