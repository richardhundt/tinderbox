# Trajectories

What an agent did inside a turn, kept beside the log: each thing that the model was sent and answered, as events of AG-UI, under the name of the turn.

**Status, 2026-12-04:** built on Richard's word ("Build it, with the retention setting"). The decision that it is not in the log is [record 0002](contributing/decisions/0002-a-trajectory-is-not-in-the-log.md). Richard has not reviewed the rules.

## What it is for

A task's history has two parts.

| | The record | The trajectory |
|---|---|---|
| What | What the roles said to each other: each message, and each turn that was parked or released | What an agent did inside one turn before it sent its message: what the model was told and asked, each tool call with its arguments and its result, what the model wrote and thought, each decision that the engine refused |
| Where | The host's log ([host.md](host.md)) | Here |
| What is decided from it | Everything: it is the state of the protocol | Nothing |

Richard, 2026-12-04, asked what defines a task's history: "The `knap` project used the AG-UI features baked into `flint-platform` to get detailed trajectories (tool call, intermediate outputs, etc.)." Without this, a page that shows a task shows "with the worker" for as long as the agent works; in a run by hand that was four minutes and eleven requests.

**It is telemetry.** Richard, 2026-12-04: "This is really closer to telemetry or logging than event sourcing." So:

- Nothing reads it to decide: no record, no turn, no fact, no scope.
- What cannot be kept fails no turn (TRAJ-9).
- It can be pruned, and the file can be deleted while the deployment does not run. What is lost is how a message came to be, never what was said.
- It keeps everything unless a deployment says for how long: Richard, on the retention, "if this will serve as episodic memory by default it might be desirable to have it retained indefinitely".

## A turn, a run, an event

| | Is | Named by |
|---|---|---|
| **Turn** | A role's turn in one enactment | The hash of the protocol, the role, and the value of each entry key: what an entry of the log and a parked turn have |
| **Run** | One ask of a turn. A turn that failed and is asked again has a second run. | A number that the store gives, never twice |
| **Event** | One of AG-UI's events, as JSON | Its place among all events of the store, never given twice |

A run begins with `RUN_STARTED` and ends with `RUN_FINISHED` or `RUN_ERROR`; the store makes those three. What is between them the filler of the agent tells:

| AG-UI's event | When |
|---|---|
| `STEP_STARTED`, `STEP_FINISHED` | A step of the turn, `work` or `decide`, begins and ends, however it ends |
| `TEXT_MESSAGE_START`, `_CONTENT`, `_END` | One whole text: `system` for what the model is told in a step, `user` for what it is asked, `assistant` for what it wrote. The decision is the last text of `assistant`: the transaction, as JSON. |
| `REASONING_START`, `REASONING_MESSAGE_START`, `_CONTENT`, `_END`, `REASONING_END` | What the model thought before an answer, when the model says so |
| `TOOL_CALL_START`, `_ARGS`, `_END` | A tool that the model calls, with its arguments whole |
| `TOOL_CALL_RESULT` | What the tool gave, or why its call did not go through |
| `CUSTOM`, with the name `refused` | A decision that the engine did not accept: `value.why` is what the model was told |

**Nothing is sent letter by letter.** A text is its three events because that is AG-UI's form, and `_CONTENT` has the whole of it. The model is asked as it was before, and not as a stream: Pydantic AI's own event stream would ask every model for a streamed answer, so the run is gone through step by step instead ([fillers.md](fillers.md), AGENT-15).

**The run is joined to the log by what both have.** When the runtime knows what came of an ask, the run ends with it:

```json
{"type": "RUN_FINISHED", "threadId": "sha256:3917…/worker/{\"taskId\":\"T-1\"}", "runId": "7",
 "result": {"cause": 1, "attempt": 1, "offset": 2, "message": "Patch1"}}
```

| Member | |
|---|---|
| `cause` | The offset of the entry that changed the role's record; `null` for a turn that was there when the deployment began, and for one that the operator released. The message's envelope has the same. |
| `attempt` | 1, or more for a turn that failed before |
| `offset`, `message` | Where the message that was sent is in the log, and its name |
| `refused` | In place of `message`: what the engine said of an answer that it did not accept |
| `error`, `why`, `again` | For an ask that failed, and then the event is `RUN_ERROR` with `code` and `message`: the name of the error, what it said, and the seconds until the next ask, `null` when the turn is parked |

A run that a process left open when it stopped is ended as `RUN_ERROR` with the code `Cut` when the deployment next starts (TRAJ-4).

## As plugins

```yaml
- id: trajectory
  name: trajectory
  config:
    file: desk.trajectories          # made when it is not there
    roles: [Refund/support]          # left out: every role that an agent fills
    longest: 4000                    # the most characters kept of what a tool gave; left out: all of it
    retention: {days: 30}            # left out: everything is kept
- id: trajectories
  name: trajectory-routes            # GET /trajectories and GET /trajectories/events
```

| Name | Class | Needs | Provides |
|---|---|---|---|
| `trajectory` | `tinderbox.runtime.TrajectoryFile` | `Runtime` | `Recorder` |
| `trajectory-routes` | `tinderbox.rest.TrajectoryRoutes` | `Recorder`, `RestApp` | Nothing |

A deployment that does not name `trajectory` keeps nothing, and its agents work as before. A run is removed when it ended longer ago than the retention, at the start and each time a run ends; a run that is open is never removed.

## Over HTTP

| Route | What | Answers |
|---|---|---|
| `GET /trajectories?role=&keys=` | Each run of one turn, in order, with its events. `role` is by the name of its protocol, `Refund/support`; `keys` is a JSON object. | 200; 404 for a role that the runtime does not have; 422 |
| `GET /trajectories/events?from=&role=&keys=` | Every event as server-sent events, from a place on: `earliest`, `latest`, which is where a stream with no `from` starts, or a place. With `role` and `keys`, of that turn alone. The `id` of an event is its place, and `Last-Event-ID` goes on after it. | 200 as a stream; 422 |

Both take **`trajectory.events:read`**; otherwise 403, `Refused`. An event has what a tool gave the agent, read through the agent's scopes, so who holds this scope sees what the agent saw: it is as strong a grant as `runtime.log:read`.

```
GET /trajectories/events?from=41

data: {"place": 41, "run": 7, "at": 1764843000.2,
       "turn": {"protocol": "sha256:3917…", "role": "worker", "keys": {"taskId": "T-1"}},
       "event": {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "knowledge_search"}}
id: 41
```

**A page** asks for the runs of the turn that it shows, and then follows the stream from the place after the last event that it has. A place that was pruned is passed over.

## The classes

| Class | Where | What |
|---|---|---|
| `TurnName`, `Run`, `Kept` | `tinderbox.trajectory` | The name of a turn; a run with its events; one event as it is kept |
| `Trajectories`, `SqliteTrajectories` | `tinderbox.trajectory` | The port, and the store in one SQLite file. A piece: it imports no other package of Tinderbox. |
| `Observe`, `AgUi` | `tinderbox.fillers` | Who an agent's filler tells; and what makes AG-UI's events from a run of Pydantic AI, one method for each thing that a subclass might say otherwise |
| `AgentEvent`, `AskEnded`, `Runtime.observed` | `tinderbox.runtime` | The two events that the runtime fires ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Events"): what an agent did in a turn, and what came of an ask. `observed` fires the first, and is what the filler of an agent is handed. |
| `Recorder` | `tinderbox.runtime` | A listener of those two that keeps what it hears, and lets many readers follow it. Steps that a subclass can change: `kept`, `fitted`, `outcome`. |

```python
recorder = Recorder(runtime, SqliteTrajectories.create("desk.trajectories"), keep=timedelta(days=30))
with recorder.listening(runtime.events):
    await runtime.run()
recorder.runs("Refund/support", {"returnId": "R-1"})
```

## Rules

| | |
|---|---|
| TRAJ-1 | The first event of a turn that has no open run opens one, which begins with `RUN_STARTED`: the turn as the thread, and the number of the run. Each event has a place, and a read is from a place on. |
| TRAJ-2 | What came of an ask ends the run: `RUN_FINISHED` with it, or `RUN_ERROR` with the name of the error and what it said. A turn with no open run has nothing to end, and nothing is kept. |
| TRAJ-3 | A turn has its runs in order, each with its events, and no other turn's. A turn that is asked again has a new run. The keys name the turn whatever their order. |
| TRAJ-4 | A run that nobody ended is ended as cut off, and the turn's next ask is a new run. |
| TRAJ-5 | A prune removes each run that ended before a time, whole. A run that is open stays. A place and the number of a run are never given a second time. |
| TRAJ-6 | The file is made or opened, and a file that is something else is refused. |
| TRAJ-7 | What an agent did is kept under its turn, and the run ends with the entry that caused the ask, which ask it was, and the offset of the message that was sent. A function at a role has no run. |
| TRAJ-8 | An ask that failed ends its run as an error, with when it is asked again; the next ask is a new run, and so is the ask after a release. |
| TRAJ-9 | A listener that fails fails no turn: what it raised is in the log of the program, and each other listener is told. |
| TRAJ-10 | The recorder keeps the turns of the roles that it is given, of what a tool gave so many characters at most, and a run for so long after it ended; with nothing given, every role, the whole, and for ever. A reader that waits is woken by an event. |
| TRAJ-11 | The plugin keeps a file beside the log, ends what a stopped deployment left open, and closes the file when it is unmounted. A role that the runtime does not have fails the plugin: under a strict start it starts nothing. |
| TRAJ-12 | `GET /trajectories` gives the runs of one turn to who holds `trajectory.events:read`, and is 403 otherwise. The gate is told of the noun. |
| TRAJ-13 | `GET /trajectories/events` is every event as a stream from a place that the reader names, of one turn when one is named; `Last-Event-ID` goes on after it; a place that was never kept is 422 before any stream; an open stream ends when the deployment stops. |

AGENT-15, what the filler of an agent tells, is in [fillers.md](fillers.md).

## A run against a model

Tried by hand on 2026-12-04, with Kindling's agent at the worker and an endpoint of Richard's; no test reaches a model. One task, one pass:

| | |
|---|---|
| Time | 135 seconds, 11 requests to the model |
| Events kept | 116: 10 tool calls with their arguments and results, 11 texts of the model's thinking, the two steps, what it was told and asked, and its decision |
| Seen while it worked | A tool call every 12 to 20 seconds, on `GET /trajectories`, asked every two seconds |
| The end | `RUN_FINISHED` with `{"cause": 1, "attempt": 1, "offset": 2, "message": "Patch1"}`; the entry at offset 2 was the worker's `Patch1`, with the envelope `{"cause": 1}` |
| What a tool gave | Up to 34,000 characters for one search: what `longest` is for |
| The reviewer, with no scope for it | 403 |

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| **AG-UI's events are the form.** | It is what the page of `knap` read, and a common form for what an agent does. The cost: one more dependency, `ag-ui-protocol` (MIT, needs Pydantic only), and a text is three events. |
| **The filler goes through a run step by step, and does not listen to Pydantic AI's event stream.** | A listener on that stream makes Pydantic AI ask the model for a streamed answer: another request to every endpoint, and the function model of the tests cannot answer it. Step by step, what is told is whole: a model's answer when it has answered, a tool's result when the tool has run. The cost: nothing letter by letter, and Pydantic AI's own AG-UI adapter is not used; `AgUi` makes the events. |
| **The recorder listens to two events of the runtime.** | The shape that was shown had an `Observers` port, and the first build a `Runtime.observe`. Since the kernel has events (2026-12-04) it is `ctx.on(AgentEvent, ...)` and `ctx.on(AskEnded, ...)`, and any other plugin hears the same. |
| **The first event opens a run; the runtime's word ends it.** | The filler does not know which ask it is, and the dispatcher does. One ask is under way at a time for a turn, so the two meet in the open run. |
| **The outcome of an ask is in the run's last event.** | A page then needs nothing else to join a run to the log. |
| **What a tool gave is kept whole unless `longest` says otherwise.** | Richard's "episodic memory by default". The cost: a search of 34,000 characters is kept as it is. |
| **A commit is not synced to the disk each time.** | What a crash loses is telemetry. The log syncs each entry. |
| **Who reads holds one scope for all of it.** | Narrower, by role or by project, has no user yet. |

## Known limits

- **A store that the log cannot make again.** That is the decision ([record 0002](contributing/decisions/0002-a-trajectory-is-not-in-the-log.md)), with what would reopen it: something that must be decided from a trajectory.
- **Only an agent tells.** A decision model and a function have no trajectory. A function of a deployment's own can call `Runtime.observed`, or fire `AgentEvent`.
- **Keeping is in the turn's way.** An event is written before the model is asked again: a write to SQLite, about a millisecond. A store that is slow slows the agent; one that fails does not fail it.
- **An agent does not read its own trajectories.** As episodic memory it would need a tool, and scopes for it. If an agent reads them, they sway which message it picks, as the knowledge base does, and never what it may send.
- **No tokens and no cost.** AG-UI's events have a place for usage; nothing fills it.
- **One process writes the file.** A reader in another process is not woken.
- **Retention is by time only,** not by size or by count.
