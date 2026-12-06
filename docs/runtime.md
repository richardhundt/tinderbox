# The runtime

The protocols of a deployment, running: the host on a log, an actor for each role, and the dispatcher that asks them. It makes the protocol side of Tinderbox mountable, so that one deployment file runs a protocol with its agents.

**Status, 2026-12-03:** built on Richard's word ("Build it"), after the shape was shown to him. Richard has not reviewed the rules. What was built differs from the shape that he saw in the places listed under "What differs from the shape that was shown". Later the same day the host's records moved to a state store, which is a plugin too: `sqlite-state` ([host.md](host.md), "The state").

## What it is for

Until this, a protocol with its actors was put together by hand in a script, as `examples/returns-desk/agent_desk.py` does: open the log, make the host, make each actor, make the dispatcher, run it. The kernel could mount the knowledge server and nothing of the protocol side. Now:

```yaml
# examples/returns-desk/tinderbox.yml, in short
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

## It is a service

`tinderbox.runtime` is the second service. It puts three pieces together, the log, the host and the actors, and changes none of them. It keeps no store: every message and every parked turn is in the log, which is the log piece's. It knows no HTTP.

```python
runtime = Runtime(log, [refund])
with runtime.assign("Refund/support", support), runtime.assign("Refund/carrier", carrier):
    await runtime.run()                # asks as the log says, until ``stop``
```

| Member of `Runtime` | What |
|---|---|
| `Runtime(log, protocols, state=None, policy=None)` | Makes the host on the log, with every role of each protocol, and with its records in the state. With no state they are kept in the process, and the host reads its log from the start. Two protocols of one name are `SameName`. With no policy, the actors' `TRANSIENT` and `PERMANENT` under the defaults of `RetryPolicy`. |
| `host` | The host. It is there from the start: it begins an enactment, submits for a role that a person acts as, and receives. |
| `roles()`, `role(name)` | A role is named by its protocol, `Refund/support`, as the gate names it. One that is not there is `UnknownRole`. |
| `assign(role, actor)` | A context manager: the role has the actor until the block is left. A second actor for a role is `TwoActors`. |
| `tell(escalate)` | A context manager: the function is called for each parked turn. |
| `await run()` | Makes the dispatcher with the actors that are there, and asks until `stop`. Each ask is a task of its own ("Asks at the same time"). |
| `open()` | The asks that are open now: the role, the enactment's keys, which ask of the turn it is, since when, and whether the actor has begun. |
| `stop()` | Ends the run. See below. |
| `asked(asked)`, `told(parked)` | The two steps that a subclass changes: what is done with each ask, and with each parked turn. Both write a line by default. |
| `parked()`, `release(role, keys)` | The operator's: the parked turns, and having one asked again. |

**A role with no actor is not asked.** What somebody else submits for it through `host` is an entry like any other.

## When each thing happens

| Moment | What happens |
|---|---|
| The runtime is mounted | The host reads from the log what it has got since its state was written; on a new state, the whole log. Any later plugin can use `runtime.host`. A state that is not of this log and these protocols is refused here. |
| An actor plugin is mounted | The actor is made and given to its role. A role that the runtime does not have is refused, and so is a second actor for a role. What fails here fails the actor's plugin, and under a strict start it starts nothing. |
| The tasks start | The dispatcher is made with the actors that are there. It first asks each role that has a message enabled, then goes on entry by entry. |
| An actor plugin is mounted while the runtime runs | The runtime gives the dispatcher the actor. The actor is asked each turn that its role is owed then. |
| An actor plugin is unmounted while the runtime runs | The runtime takes the actor away. The role is not asked, and its turns are owed until it has an actor again. |
| An agent's turn begins | The agent has the tools that are offered to its role at that moment, whatever the order of the entries and whenever the offer was made. |
| The kernel stops | The run ends before any plugin is unmounted. |

## Asks at the same time

The runtime runs each ask as an `asyncio` task of its own. The host's dispatcher says which turn is due, and the runtime starts a task for it ([host.md](host.md), "Lanes").

A **lane** is one role in one enactment: `Refund/support` in the return R-1.

| Subject | What holds |
|---|---|
| Asks of different lanes | They are open at the same time. This covers two enactments of one role, and two roles of one enactment. |
| Asks of one lane | A lane has one ask at a time. When its record changes while its ask is open, the role is asked once more after that ask. |
| A limit | The runtime has none. A limit is a plugin that holds an ask in a listener of `Asking`; Tinderbox ships one, `ask-limits` ([limits.md](limits.md)). |
| A listener of `Asking` that waits | It holds its own ask. Every other ask goes on. |
| An actor that is a plain function | It holds the event loop while it runs. Only an actor that awaits lets other asks run meanwhile. |
| An error that nobody takes | It ends the run and is raised (RUNTIME-8). The runtime first cancels each other ask that has not ended. Nothing was written for those asks, so their turns are owed. |
| The order of the log | The log has the messages in the order in which the asks ended. |

`runtime.open()` lists the asks that are open now, in the order in which they began:

| Key of an `Open` | Meaning |
|---|---|
| `role` | The role, by the name of its protocol: `Refund/support`. |
| `keys` | The entry keys of the enactment: `{"returnId": "R-1"}`. |
| `attempt` | Which ask of the turn this is. It is 2 or more for a turn that failed and is asked again. |
| `since` | When the ask began, in seconds since the epoch. |
| `begun` | Whether the actor has begun. Until then the ask waits in a listener of `Asking`. |

## Stopping

| State of an ask when `stop` is called | What happens |
|---|---|
| Its actor works | The run ends when that ask is done. Its message is in the log, or nothing is. Nobody is asked after the stop. |
| Its actor has not begun: the ask waits in a listener of `Asking` | The runtime cancels the ask at once. Nothing was written for it, and its turn is owed. |
| It failed, and the operator is being told of the parked turn | The run ends when the telling is done. The turn is in the log as parked already. |
| No ask is open: the run waits for an entry, or for the time of a turn that failed | The run ends at once. |

Under the kernel the open asks have the kernel's grace, ten seconds, and are then cancelled. **A cancelled ask wrote nothing.** The turn is still owed, and the next start asks it again, with `attempt` 1. So a deployment can be stopped at any moment, and no message is lost or sent twice.

## From a charter to a protocol document

A deployment names protocol documents under `protocols`, and flint-lang's loader refuses one unless a verdict in it shows the protocol safe. A document is made from its charter:

```bash
python -m tinderbox.runtime compile refund.charter       # writes refund.protocol.json beside it
```

flint-lang compiles the charter and its verifier gives the verdict; the command puts the two together. `--protocol` names the protocol of a charter that has several, `--out` the file, and `--budget` how many states each search of the verifier may try (3000). In Python it is `document_of(text, name=None, budget=3000)`. A protocol that is not shown safe within the budget is `NotShownSafe`, with what the verifier found, and nothing is written.

## The plugins

| Name | Class | Needs | Provides | Settings |
|---|---|---|---|---|
| `sqlite-log` | `LogFile` | Nothing | `Log` | `file`: made when it is not there |
| `sqlite-state` | `StateFile` | Nothing | `StateStore` | `file`: made when it is not there, and its rows are then made from the log |
| `memory-state` | `StateInMemory` | Nothing | `StateStore` | None: the records are kept in the process |
| `runtime` | `ProtocolRuntime` | `Log`, `StateStore` | `Runtime`, `Toolsets` | `protocols`: the documents; `retry`: `attempts`, `delay`, `factor`, `longest` |
| `runtime-routes` | `tinderbox.rest.RuntimeRoutes` | `Runtime`, `RestApp` | Nothing | None |
| `event-routes` | `tinderbox.rest.EventRoutes` | `Runtime`, `RestApp` | Nothing | None: the log as a stream, `GET /events` |
| `trajectory` | `TrajectoryFile` | `Runtime` | `Recorder` | `file`, `roles`, `longest`, `retention`: what the agents did in each turn, kept beside the log ([trajectory.md](trajectory.md)) |
| `trajectory-routes` | `tinderbox.rest.TrajectoryRoutes` | `Recorder`, `RestApp` | Nothing | None: `GET /trajectories`, `GET /trajectories/events` |
| `function` | `FunctionRole` | `Runtime` | Nothing | `role`; `function`: `module:name` |
| `agent` | `AgentRole` | `Runtime`, `Toolsets` | Nothing | `role`, `model`, `brief`, `instructions`, `prompts`, `limits`, `attempts`, `settings` |
| `decision` | `DecisionRole` | `Runtime` | Nothing | `role`, `model`, `brief`, `instructions`, `prompts`, `ontology`, `threshold`, `settings` |
| `knowledge-tools` | `tinderbox.tools.KnowledgeToolsFor` | `KnowledgeService`, `Toolsets` | Nothing | `roles`, `prefix`, `descriptions`, `limit` |

**The model of an entry.** `model: {name, url, key_env}`. For an agent, `url` is an endpoint that speaks OpenAI's chat completions; with no `url`, `name` is Pydantic AI's own name for a model, `provider:model`. For a decision model, `url` is an endpoint that speaks `/v1/systemone`. `key_env` names the variable of the environment that has the key. The key is in no file and is printed nowhere; a variable that is named and not set is refused before anything starts. Only the key comes from the environment: `url` and `name` are settings of the entry, and `name` must be given. Where they are a machine's own, they go in a patch of that machine which the repository does not keep, as its port does ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Patches"); `examples/returns-desk/tinderbox.yml` does so with `local.yml`. Give such a patch by name: a file `tinderbox.patch.yml` beside the root is read without being named, by a test of the deployment too.

**`limits` and `settings` are Pydantic AI's.** `limits` is its `UsageLimits` (`request_limit`, `tool_calls_limit`); a member that it does not have is refused. `settings` goes to the model as its settings (`temperature`, `timeout`) and is not checked here.

**A kind of actor of your own** is a subclass of `RoleActor` with one step:

```python
class RulesRole(RoleActor[RulesConfig]):                  # RulesConfig is a RoleConfig with more
    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        return RuleSet(protocol, self.config.rules)
```

`protocol` is flint-lang's `flint.model.protocol.Protocol`, `role` is the role's name within it, and the result is a `tinderbox.host.Actor`: a function from a turn to a transaction or nothing, plain or a coroutine.

**A kind of actor may need more than the runtime, and do more when it is mounted.** A subclass widens `needs`, calls `await super().mount(ctx)` first, which gives the role its actor, and then does its own: it listens to an event, or adds a route to the app. Kindling's `Workshop` needs `Runtime` and `RestApp`, puts a workspace back before each ask of another role (`Asking`), and serves a route (its note 031).

**A role type is a name for a reader of the charter.** A charter gives each role a role type, such as `User` or `Service`. Tinderbox reads none of them: every role is asked, asked again, parked and shown alike (flint-lang's specification, 5.2). What makes a role a service is its actor, and how it is written with its protocol. Richard, 2026-12-05: "We designed this from the start to have oracles and other deterministic roles participate. They just need to be written - along with the protocol - to either never fail, or when they do to communicate failure via a protocol message, so everything stays in band." So each way that a service role's work can fail in its domain is a message of the protocol, and only a bug raises (Kindling's note 030).

`AgentRole` and `DecisionRole` have two more steps, `model` and `prompts`, and `kind`, the class of the actor: a deployment that wants its own subclass of `AgentActor` sets it.

## Tools are offered to roles

`Toolsets` is a service that the runtime provides. Whatever has tools offers them to roles, and the agent of a role has, in each turn, what is offered to its role when the turn begins. A plugin can therefore offer tools, or withdraw them, while the agent is mounted:

```python
await ctx.enter(ctx.get(Toolsets).offer(["Refund/support"], KnowledgeTools(service)))
```

So an agent's entry names no tools, and a plugin that brings tools knows no agent. `knowledge-tools` does this for the knowledge tools ([tools.md](tools.md)); the plugin `mcp` does the same for the tools of an MCP server, with Pydantic AI's toolset for it ([mcp.md](mcp.md)).

## Somebody from outside: a role, or an operator

Richard, 2026-12-03, of a person in a browser: "in practical terms you'd expect the server to store the state for you and you'd just address it". And of two tabs that both send: "Is that possible to detect where the 2nd is a conflict? [...] so one of them gets a 409?" The runtime holds the record, so the engine refuses the second message at once.

```python
desk = runtime.acting("Refund/support")       # a caller whose token is for that role
desk.turns()                                  # what the role can send now, in each enactment
desk.submit(transaction, by="alice")          # the engine decides; the entry says who sent it

held = await gate.held("operator")            # what the gate says the caller's role holds
runtime.operating(held).release("Refund/support", {"returnId": "R-1"})     # takes runtime.parked:write
await runtime.operating(held).consumers()     # how far each consumer of the log has come; takes runtime.consumers:read
```

**A role of a protocol is the right to act as it.** Whoever is let in as `Refund/support` reads that role's turns and records and sends its messages, and nothing of another role. No scope is asked. Who is let in as a role is identity's to say: a principal is bound to the role and has a token for it ([identity.md](identity.md)). This is Claude's answer to open point 6 of the founding note, "who may submit as a role", and Richard's to overrule.

**To operate a deployment takes scopes** on the runtime's own nouns. Richard, 2026-12-04, of the operator: "Can it also be constrained with scopes against the API?", and of a person at a page: "I'd reached the same conclusion that we'd need both", a role of a protocol that also watches everything. So there is no list of operators: an operator is any role that holds some of these, and it can be a role of a protocol.

| Scope | Lets a role |
|---|---|
| `runtime.log:read` | See every entry of the log on the stream, whatever role sent it |
| `runtime.parked:read` | See the parked turns |
| `runtime.parked:write` | Have a parked turn asked again |
| `runtime.consumers:read` | See how far each consumer of the log has come, and what it set aside |
| `runtime.consumers:write` | Have a consumer retry, and rewind |

- **They are grants in the gate,** like every other: `python -m tinderbox.service grant DIR operator runtime.parked:read`, or `python -m tinderbox.gate grant` for a deployment with no knowledge service ([gate.md](gate.md)). What a role holds is asked at each request, so a grant that is taken is gone from the next.
- **A noun with a dot is somebody's own,** and only a scope that names it allows it: `*:read` is every entity type and does not reach `runtime.log`.
- **The runtime refuses, and the gate says what is held.** The surface asks the gate for the scopes of the caller's role and hands them to `runtime.operating(scopes)`. The two services still do not know each other.
- **From a shell nothing is asked:** `python -m tinderbox.runtime parked` and `release` are for whoever has the files.

| Member | What |
|---|---|
| `runtime.acting(role)` | The runtime as that role acts in it. A role that is no role of a protocol here is `MayNotAct`. |
| `Acting.turns(limit=50)` | A turn for each enactment that the role can send in, the one that began first here first. |
| `Acting.opening(seed=None)` | The turn by which the role can begin an enactment, or `None`. |
| `Acting.record(keys)` | The role's record of one enactment, or `None`. |
| `Acting.submit(transaction, by=, seed=None)` | Sends a filled template as the role. What the engine says comes back. The entry of an accepted message has `{"by": ...}` as its envelope. A transaction of another protocol is an error. |
| `runtime.operating(scopes)` | The runtime as whoever holds those scopes operates it. Each method is the gate's `Refused` unless a scope allows it. |
| `Operating.parked()`, `Operating.release(role, keys)` | The parked turns, each with its role by the name of its protocol; and the release of one. |
| `runtime.watching(role, scopes)` | The runtime as that role watches its log: every entry with `runtime.log:read`, or else as a role of a protocol. What is neither is `MayNotAct`. |
| `Operating.shows(entry)`, `Acting.shows(entry)` | Whether the watcher sees an entry of the log. With `runtime.log:read` each; a role the entries of the messages that it sent or received. |
| `runtime.attach(name, consumer)` | Names a consumer of the log, until the block is left. A second one by a name is `TwoConsumers`. |
| `runtime.events` | Where the runtime fires its events ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Events"): under the kernel they are the kernel's, so a plugin listens with `ctx.on`. `TurnParked`: a turn was parked. `AgentEvent` and `AskEnded`: what an agent does in a turn and what came of each ask; a listener that fails fails no turn ([trajectory.md](trajectory.md), TRAJ-9). Three waterfalls, with no listener of Tinderbox's own: `Asking` around each ask of an actor; `ModelRequesting` around each request of an agent to its model, with Pydantic AI's request; `ToolCalling` around each tool that an agent calls, with the tool's name, the id of the call and the arguments as the tool's schema took them. The plugin `agent` gives its actor `FiresEvents`, a capability of Pydantic AI that fires the last two. |
| `Operating.consumers()`, `Operating.retry(name)`, `Operating.rewind(name, offset=0)` | How far each consumer has come and what it set aside; a retry of what one set aside; a rewind of one. A name that no consumer has is `UnknownConsumer`. |

A role that has an actor can be sent for from outside too. The engine takes the message that comes first and refuses the other, whoever sent it.

### Over HTTP

`runtime-routes` adds these to the app of the deployment ([server.md](server.md) has the app and the sign-in). Each is behind a bearer token for one role, from `POST /token`.

| Route | What | Answers |
|---|---|---|
| `GET /turns?limit=` | The turns of the caller's role | 200 |
| `GET /opening?seed=` | The turn by which the role can begin an enactment | 200; 404 when it can begin none |
| `GET /record?keys=` | The role's record of one enactment; `keys` is a JSON object | 200, 404 |
| `POST /messages` | A filled template, sent as the caller's role: `{"transaction": {...}, "seed": null}` | See below |
| `GET /parked` | The parked turns; takes `runtime.parked:read` | 200, 403 |
| `POST /parked/release` | Have one asked again, at once: `{"role": ..., "keys": {...}}`; takes `runtime.parked:write` | 204, 404, 403 |
| `GET /consumers` | Each consumer of the log: its name, the offset that it applies next, the end of the log, and what it set aside; takes `runtime.consumers:read` | 200, 403 |
| `POST /consumers/{name}/retry` | Have one try what it set aside again, at once. The answer has the offsets that are applied now, and what stays; takes `runtime.consumers:write` | 200, 404, 403 |
| `POST /consumers/{name}/rewind` | Have one apply the log again from an offset: `{"offset": 0}`; takes `runtime.consumers:write` | 204, 404, 422, 403 |

`event-routes` adds one more, which a deployment names apart:

| Route | What | Answers |
|---|---|---|
| `GET /events?from=` | The log as server-sent events, from an offset on ("The log as a stream" below) | 200 as a stream; 401, 403, 422 |

| The engine says | Status |
|---|---|
| `accepted` | 201, with the offset of the entry |
| `duplicate` | 200: the same message again, a second click |
| `refused`, `conflict` | 409, with the engine's reasons: the second tab |
| `malformed` | 422 |

**A filled template** is the template of a turn with a value for each name that it supplies. From a turn's template

```json
{"protocol": "sha256:8ad5…", "message": "Approve", "keys": {"returnId": "R-1"},
 "in": {"item": "Trail Runner shoes, size 44"}, "supply": ["decision", "label"]}
```

a page sends

```json
{"transaction": {"protocol": "sha256:8ad5…", "message": "Approve", "keys": {"returnId": "R-1"},
                 "out": {"decision": "approved", "label": "RET-1"}}}
```

`protocol`, `message` and `keys` are as the template has them, `out` has each name of `supply`, and `in` is left out. In Python, flint-lang's `Engine.fill(template, {...})` makes it.

A token for a role that is no role of a protocol here is 403, in the runtime's words. A message that the role does not send, and one of another protocol, is 422. The routes hold no rule of their own: they take the role from the token, ask the runtime, and turn its answer into a status.

`examples/returns-desk/person.yml` is a patch over the example's deployment file that puts a person at support in place of the model. Tried by hand on 2026-12-03 under the real web server: the approval was 201, the same again 200, a rejection after it 409, and the functions carried the return on to support's next turn.

## The operator

A turn that failed is asked again under the retry policy, or parked ([host.md](host.md)). The runtime writes a line `PARKED Refund/support {...}` at the level of an error, and fires `TurnParked`.

```bash
python -m tinderbox.runtime parked desk.sqlite refund.protocol.json --state desk.state
python -m tinderbox.runtime release desk.sqlite refund.protocol.json Refund/support '{"returnId": "R-1"}' --state desk.state
```

With `--state`, the state file of the deployment, a command reads the parked turns from there and writes a release to it too. Without, it reads the whole log, and a deployment with a state file catches its state up at its next start.

**These two are for a deployment that does not run;** while it runs, an operator uses `POST /parked/release`. A log has one host at a time: a release from a shell is a second writer, and a runtime that runs on the same log stops at its next message. The turn that was released is asked when the deployment next starts.

### The log as a stream

Richard, 2026-12-03, of the application he built on the platform: it "depends heavily on being able to register a consumer which exposes an SSE stream and treating the plane as an event source". Here the stream needs no consumer to be registered. `event-routes` adds one route:

```
GET /events?from=latest            Authorization: Bearer ...

data: {"offset": 41, "entry": {"form": "host.entry/1", "kind": "sent", "role": "support", "message": {...}, "envelope": {"by": "alice"}}}
id: 41
```

| | |
|---|---|
| `from` | An offset of the log, `earliest`, or `latest`, which is what a stream with none starts at. |
| On a reconnect | The `id` of each event is the offset of its entry. A browser that was cut off sends the last one as `Last-Event-ID`, and the stream goes on after it, whatever `from` says. |
| What comes | The entries that the log has from there, and then each entry as it is added, until the deployment stops. |
| Who sees what | A token for a role that holds `runtime.log:read` gets each entry. Otherwise a token for a role of a protocol gets the entries of the messages that the role sent or received, and no parked turn. Any other role is 403. |
| What is wrong | A start that the log does not have is 422, as an error and before any stream. A browser's `EventSource` does not try again after it: the reader was reading another log. |

**The reader keeps its place; the server keeps none.** That is the model of the log: "each store keeps its own offset and the log knows nothing about it".

| A reader that | Gets each entry |
|---|---|
| applies an entry and then stores its offset, and comes back with it | At least once |
| starts at `latest` each time | At most once: what was added while it was away is gone. That is enough for a nudge to a view that reads again anyway, and for nothing else. |

A page that is loaded again has no last `id`: a reader that must miss nothing stores its offset itself.

**One task waits for every reader** (`tinderbox.runtime.Feed`). Reading does not block, so each stream reads the log from its own offset. Waiting for an entry that is not there does block, and every stream that waits is at the end of the log, whatever offset it began at: one task waits there, in one thread, and wakes them all. Nothing is kept for a stream between two reads, so a slow reader slows only itself.

```python
feed = Feed(runtime)                                   # the plugin makes it, and runs it as its task
feed.start("latest"); feed.after("41")                 # where a reader starts, and where one goes on
async for kept in feed.follow(start, runtime.watching(role).shows): ...
```

Tried by hand on 2026-12-03 under the real web server, with a function at each role: one return, begun over HTTP, came to an operator's stream as twelve events, offsets 0 to 11, and to support's stream as the four entries of its own messages. A stream that came back with `Last-Event-ID: 11` got nothing more; `from=999` was 422 and no token 401.

**What a nudge does not promise.** An entry is sent as soon as it is in the log. The bridge writes its facts after that ([decision 0001](contributing/decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md)), so a view that reads the knowledge base again at each event can read it before the facts of that event are there. A view that must be level with the event reads the runtime: `GET /turns`, `GET /record`. Holding an event back until a consumer has passed its entry is not built: the `Consumer` port has no way to wait for a position.

**A stream is not a `Consumer`.** The port below is the operator's view of something in the deployment that makes something from the log and keeps a place of its own. A stream lasts as long as its connection, and goes back by connecting again with another offset.

### The consumers of the log

A consumer reads the log by offset and makes something of it. The bridge, which writes the facts of each message to the knowledge base, is the one there is ([bridge.md](bridge.md)). Each keeps its own place, where it keeps what it makes. The log knows nothing of its consumers: there is no commit to it and no group. The word is Kafka's, for a reader that is assigned the log and seeks to an offset that it stored itself. Richard, 2026-12-03, of Claude's first word for it: "I'd rather call it 'subscriber' or 'consumer' since 'follower' isn't commonly used".

The runtime knows a consumer by a name and by a port of three methods, and asks nothing of it by itself. The port is for the operator.

```python
class Consumer(Protocol):
    async def position(self) -> Place: ...               # .offset, and .set_aside: each with offset, error, why
    async def retry(self) -> list[int]: ...              # the offsets that are applied now
    async def rewind(self, offset: int = 0) -> None: ... # an offset that the log does not have is a ValueError

with runtime.attach("bridge", bridge): ...               # the bridge's plugin does this, by the id of its entry
```

```json
[{"name": "bridge", "offset": 40, "end": 40,
  "set_aside": [{"offset": 17, "error": "NotFound", "why": "there is no Order 'O-9'"}]}]
```

| | |
|---|---|
| `offset`, `end` | The consumer has applied everything when the two are the same. An entry that is set aside counts as passed. |
| A retry | Tries each entry that is set aside again, at once, while the deployment runs. A start does the same. |
| A rewind | Puts the consumer at an offset of the log, and it applies each entry from there again. It takes nothing away: a fact that a changed mapping does not make any more stays. |

**Why the port is in the runtime.** The routes are in `tinderbox.rest` and the bridge is `tinderbox.bridge`. Both are surfaces, and no surface imports another (`tests/test_pieces.py`). The bridge's plugin needs the runtime already, so it attaches there, and the routes ask the runtime, as they do for a parked turn. The runtime still knows nothing of the knowledge service.

**The dispatcher does not wait for a consumer** ([decision 0001](contributing/decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md)). The strengthening that the record keeps, a wait before an ask until a consumer has reached an offset, would be a step here. It is not built.

## Rules

| Rule | |
|---|---|
| RUNTIME-1 | The runtime takes every role of each protocol, and names a role by its protocol. The host is there from the start. A role that is not there is `UnknownRole`; two protocols of one name are `SameName`. With no policy, the errors of the actors that a model drives are a failed turn, each of its kind. |
| RUNTIME-2 | A role has its actor until the block is left. What is no function, a role that is not there, and a second actor for a role are refused, and take nothing away. A role with no actor is not asked. |
| RUNTIME-3 | The actors are asked as the log says, until the runtime is stopped: what was there when it began, and what comes while it runs. An actor may be a coroutine function. Each message is sent once. |
| RUNTIME-4 | It keeps nothing: a runtime made on the same log, with nothing of the one before, goes on to the end. An ask that is cut off wrote nothing, and is made again. |
| RUNTIME-5 | A stop waits for an ask whose actor works, and nobody is asked after it. Otherwise the run ends at once: while it waits for an entry, and while a turn that failed waits to be asked again, which is then not parked. A stop before the run has begun ends it as soon as it begins. |
| RUNTIME-6 | A role is given its actor, and the actor is taken away, also while the runtime runs. An actor that comes is asked each turn that its role is owed; when it has gone, its role is not asked. An actor that was given with a `fault` and raises an error which the policy does not name is withdrawn, the fault is called, the turn stays owed, and the run goes on. A second run of a runtime that runs is `Running`. |
| RUNTIME-7 | A turn that failed is asked as often as the policy says and then parked: in the log, in a line of the program's log, and told to each listener of `TurnParked`, which may be a coroutine function. A runtime that begins on the log does not ask it, and tells of it again. A release while it does not run is asked at the next run; one while it runs, at once. |
| RUNTIME-8 | An error that the policy does not name, of an actor that was given with no `fault`, ends the run and is raised. Nothing is written for it, and the runtime can run again. |
| RUNTIME-9 | Each ask is one step that a subclass changes. By default a failed ask, an answer that the engine does not accept, and a parked turn are each a line, with the role by its name. |
| RUNTIME-10 | From a shell, for a deployment that does not run: the parked turns, each with its role by its name, and the release of one. What is not parked, keys that are no object, a role and a log that are not there are said. With the state file of the deployment, the parked turns are read from it and a release is written to it; a state of another log is said. |
| RUNTIME-11 | From a shell, the protocol document of a charter: flint-lang's compiler and its verifier's verdict together, written beside the charter, and what a deployment loads. A charter with several protocols has one named. A protocol that is not shown safe within the budget is refused with what the verifier found, and nothing is written. |
| RUNTIME-12 | The runtime fires its events: what came of each ask, and `Asking` as a waterfall around each ask of an actor. A listener that goes on changes nothing; one that hands another turn on has the actor asked with it; one that does not go on keeps the actor from being asked, and nothing is sent; one that answers in the actor's place has its answer submitted. |
| RUNTIME-13 | `ModelRequesting` and `ToolCalling` are waterfalls around a request of an agent to its model and around a tool that it calls. With no listener the agent works as it does with no capability. A listener that goes on sees the turn, the request or the tool with its arguments, and what came back; one that hands other arguments or another request on has the tool run or the model asked with those; one that does not go on answers in the tool's or the model's place. |
| RUNTIME-14 | The runtime runs each ask as a task of its own. Asks of two enactments of one role, and of two roles of one enactment, are open at the same time. The runtime has no limit of its own. |
| RUNTIME-15 | A listener of `Asking` that waits holds its own ask, and every other ask goes on. |
| RUNTIME-16 | A stop takes no further turn, cancels each ask whose actor has not begun, and ends when each ask whose actor works has ended. A cancelled ask's turn is owed. The actor has begun also when a listener went on to it from a task that the listener made. |
| RUNTIME-17 | A fault that nobody takes ends the run and is raised. The other asks that have not ended are cancelled, and their turns are owed. An error of the runtime's own step `asked` ends the run in the same way. |
| RUNTIME-18 | `open()` names each open ask with its role, the keys of its enactment, its attempt, since when, and whether its actor has begun, in the order in which the asks began. |
| RUNTIME-19 | A message that an ask gives after its record changed is checked by the engine as any other: one that is no longer enabled is refused, and the role is asked for the new record. |
| OFFER-1 | Tools are offered to roles until the block is left, in the order of the offers. A role that is named twice is offered them once. A role that is not there is refused, and then nothing is offered. |
| ROLE-1 | `sqlite-log` provides the log of a file under the root, which is made when it is not there, and that is said. It is closed at unmount. A file that is no log is refused. |
| ROLE-2 | `runtime` makes the runtime of its documents, taken from the root, with the numbers of `retry`, and runs it as its task. A document that no verdict shows safe is refused at mount by flint-lang's loader. |
| ROLE-3 | An actor plugin gives one role its actor from its mount until it is unmounted. A role that is not there, and a second actor for a role, are refused at mount. Either fails the actor's plugin, and under a strict start it starts nothing. A kind of actor is a subclass with one step and settings of its own. |
| ROLE-4 | `function` names its function as `module:name`. What is not there, not of that form, or no function is refused. |
| ROLE-5 | A deployment runs the returns desk to its end. Stopped while an actor is asked, the ask has the grace and is cut off; the run has ended before any plugin is unmounted. Started again on the same file, it goes on, and each message is sent once. Started a third time, it sends nothing. |
| ROLE-6 | `agent` is made with the settings of its entry. In each turn it has the tools that are offered to its role when the turn begins: also those of a plugin that is listed after it, and of a plugin that is added while the agent is mounted. With nothing offered it has no tools and is told of none. Its model is at the endpoint of the entry, with the key from the environment; a variable that is not set fails the plugin, and under a strict start it starts nothing. |
| ROLE-7 | `decision` is made with the ontology, the threshold and the settings of its entry, and its model is at the endpoint of the entry. |
| ROLE-8 | The plugins are named by entry points, and the plan puts them in order from what each needs. |
| ROLE-9 | `sqlite-state` provides the state of a file under the root, which is made when it is not there, and that is said. It is closed at unmount. A deployment that starts again finds its state level with its log, with the same rows; with the file deleted, the next start makes it again from the log. A state that is not of the log fails the runtime's plugin, and under a strict start it starts nothing; a file that is no state is refused. `memory-state` keeps the rows in the process. |
| ROLE-10 | Under the kernel the runtime fires among the kernel's events, and a plugin listens through its context, whatever the order of the entries, until it is unmounted. |
| ROLE-11 | The plugin `agent` gives its actor what fires `ModelRequesting` and `ToolCalling` on the kernel's events: a plugin of the deployment is around a tool of the agent. |
| ROLE-12 | Two groups of a deployment each run their protocols on a log, a state and a runtime of their own, in their own directories ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Groups"). Each runtime fires its events in its group, and a listener at the top hears both. |
| ROLE-13 | An actor plugin is added, replaced and removed while the runtime runs, and the runtime is not mounted again. An actor's error that the retry policy does not name is a fault of its own plugin: the kernel marks that plugin as failed, the runtime and every other plugin stay as they are, nothing is parked, and the turn is asked when the role has an actor again. |
| ACT-1 | A role of a protocol of the runtime acts. Any other is `MayNotAct`: an operator's, a role by its bare name, a role of a protocol that is not here. |
| ACT-2 | A role sees its own turns, the one that began first here first and no more than the limit; the turn that begins an enactment, when it can begin one; and its record of one enactment. |
| ACT-3 | A message is sent as the role, and the engine's word comes back: `accepted`, `duplicate`, `refused`, `malformed`. The entry of an accepted message says who sent it. A message that another role sends, and a transaction of another protocol, is an error. Nothing is written but for what was accepted. |
| ACT-4 | To see the parked turns takes `runtime.parked:read`, and to release one `runtime.parked:write`; neither is given by the other, by a scope on an entity type or with a `*` for the noun, or by another noun of the runtime. What is not held is the gate's `Refused`. The parked turns are shown each with its role by its name; a release while the runtime runs is asked at once. What is not parked is `False`, and a role that is not there is `UnknownRole`. |
| ACT-5 | A person and the actors take part in one enactment: what the person sends is an entry like any other, and the roles that it reaches are asked. |
| TURN-1 | Over HTTP a caller sees the turns of the role of its token: the role by its name, the hash of the protocol, the enactment, the templates and the record. No token is 401; a token for a role that is no role of a protocol here is 403. |
| TURN-2 | A filled template is sent as the role, and the engine's word is the status: 201, 200 for the same again, 409 with the reasons, 422. The entry says who sent it. The runtime goes on from it. |
| TURN-3 | A role begins an enactment through `GET /opening` and `POST /messages`, and reads its record by the keys of the enactment. What is not there is 404; keys that are no JSON object are 422. |
| TURN-4 | Who holds the scopes sees the parked turns and releases one while the deployment runs, and the turn is asked at once. A role of a protocol can hold one. What a role holds is asked of the gate at each request: a grant that is taken is gone from the next. Without the scope it is 403, `Refused`; what is not parked, and a role that is not there, is 404. |
| TURN-5 | The API says what it is: each route but the sign-in takes the token, each body and answer is a named model, each status of a sent message is in the document. A deployment has the routes of what it names and no other. |
| TURN-6 | The plugins: the app signs in by the identity of the deployment and its routes are over the runtime that was shared with it, until they are unmounted. The app needs an identity, and the routes the app and the runtime. Two identities are refused; routes without what they are over are said by name. |
| TURN-7 | An enactment of a protocol with external parameters is begun with its seed: `GET /opening?seed=` gives the turn, and the message is sent with the seed, which its entry keeps. Without the seed it is not accepted. |
| CONSUMER-1 | A consumer of the log is attached to the runtime by a name, until the block is left; the consumers are in the order in which they were attached. A second one by a name is `TwoConsumers` and takes nothing away; a name that none has is `UnknownConsumer`. The runtime asks nothing of a consumer by itself. |
| CONSUMER-2 | Who holds `runtime.consumers:read`, and nobody else, sees each consumer: its name, the offset that it applies next, the end of the log, and each entry that it set aside, with the offset, the name of the error and what it said. |
| CONSUMER-3 | Who holds `runtime.consumers:write` has one consumer retry: the offsets that are applied now, and what stays set aside as it was said this time. And has it rewind to an offset, from the start with none: it applies the log again from there. An offset that the log does not have is the consumer's `ValueError`, and moves nothing. A name that no consumer has is `UnknownConsumer`. Who may only see the consumers does neither, and nothing is done. |
| CONSUMER-4 | Over HTTP, an operator sees the bridge of a deployment as a consumer, by the id of its entry. Entries that the knowledge service refused are shown as set aside; a retry applies them when what was wrong is mended, and says so. A rewind while the deployment runs makes again what was deleted, and changes nothing else. Without the scope it is 403, no token 401, a name that no consumer has 404, an offset that the log does not have 422. The gate of the knowledge server is the one that is asked, and is told of the runtime's nouns; a scope that is taken is gone from the next request. Each route takes the token, and each body and answer is a named model. |
| EVENT-1 | A reader starts at an offset of the log, as a number or its digits, at `earliest` or at `latest`; the end of the log is an offset to start at. One that comes back goes on after the last entry that it had. An offset or an entry that the log does not have, and what is no start, is a `ValueError`. |
| EVENT-2 | Each reader of the feed gets each entry from its own offset, once and in order: what the log has, across batches, and then what comes. A reader that comes back after its last entry misses nothing; one that comes back at the end misses what was added meanwhile. A reader that leaves takes nothing from the others. |
| EVENT-3 | With `runtime.log:read` a role watches every entry, whether or not it is a role of a protocol; no other scope is that one. Without it a role of a protocol sees the entries of the messages that it sent or received in its protocol, and no other: nothing of another role, no parked turn. Each entry of a message is seen by exactly one role. What is neither watches nothing. |
| EVENT-4 | One task waits for every reader: forty readers at the end take no thread. A stop ends each reader at once, and the run within `idle`. A feed that was stopped gives nothing, and runs again. A reader that began before the feed ran is woken when it runs. |
| EVENT-5 | Over HTTP the log is a stream of server-sent events from an offset that the reader names: each entry one event, its `id` the offset and its data the entry, what is there and then what comes. With no `from` it starts at the end. `Last-Event-ID` goes on after that entry, whatever `from` says. |
| EVENT-6 | A role's token gets the entries of its own messages, with the gaps of the others. No token is 401; a role that is no role of a protocol here and does not hold `runtime.log:read` is 403; a start that the log does not have is 422, as an error and no stream. The API says what the stream takes and what one event holds. |
| EVENT-7 | `event-routes` needs the runtime and the app, shares the feed of the runtime's log with the app, and adds the route, until it is unmounted. A deployment that stops ends each open stream at once: the server tells the app before it stops, and does not wait out its grace. |

[tools.md](tools.md) has TOOL-9 and TOOL-10 for the knowledge tools as a plugin and for the example deployment, and [plugins.md](plugins.md) has what changed in the kernel.

## What differs from the shape that was shown

| The shape said | What is built | Why |
|---|---|---|
| One change in the kernel: tasks end before any plugin is unmounted. | That, and three smaller ones: `ctx.ready`, a settings type read through a base class, and `module:name` for any member. | `ready` is what makes the row above work, and is Cordis's `ready` event. The second came out of a test: a plugin of `RoleActor` with no settings of its own got the wrong type. |
| Releasing a parked turn needs the kernel stopped; no command was named. | `python -m tinderbox.runtime parked` and `release`, for a deployment that does not run. | Without them a parked turn could not be released at all from a deployment file. |
| Nothing on the knowledge tools' roles. | `knowledge-tools` asks the knowledge service for the scopes of each role when it is mounted. | A role that the gate does not have would have every call refused. That is a deployment set up wrong, and it is said before anything starts. |
| Nothing on logging. | `python -m firebox run` writes what the plugins log, from `--log` up, `info` by default. | A deployment that runs a protocol says each message that is sent. |

## A run against a model

By hand, 2026-12-03, on the endpoint that Richard allowed for such runs; no test reaches a model. `examples/returns-desk/tinderbox.yml` with a patch that names the endpoint, the log and the knowledge base, after `python deployment.py kb --returns 4`.

| | |
|---|---|
| Returns | 4, each ended; the run ended by itself and the command with 0 |
| Requests to the model | 40, for the 7 turns of support |
| Entries in the log | 42 |
| The worn item | Rejected, with the policy as the reason |
| The one refund over 200.00 | Escalated to finance, with the price of the order as the knowledge base has it |
| What support read with | The knowledge tools, which its entry does not name: the `knowledge-tools` entry offered them to its role |

One run of one model. A stop in the middle and a start again were not done by hand; ROLE-5 does them with functions as actors.

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| **A stop cancels an ask whose actor has not begun.** | Such an ask only waits in a listener, for a slot for one. Without this, a plugin that holds asks would hold a stop until the kernel's grace ran out. The cost: a listener that did work before it went on has that work cut. |
| **After a fault, an ask that has ended is not cancelled.** | Its message is in the log, and only the listeners of `AskEnded` are still being told: the trajectory of that ask gets its end. The cost: the run ends that much later. |
| **`open()` is on the runtime, with no route over HTTP.** | The runtime has the tasks. A route is for whoever needs one. |
| **The host takes every role of each protocol.** | There is no transport between two hosts yet, so a message between two roles is delivered here. The cost: a deployment cannot run one role of a protocol and leave the others to another host. |
| **The log is a plugin of its own, which provides `Log`.** | Another store is another plugin, and the bridge to the knowledge base will need the same log. The cost: one more entry in the file. |
| **The log file is made when it is not there.** | The first start of a deployment has no log yet. The cost: a path written wrong starts on an empty log and says only that it made one. |
| **Tools are offered to roles; an agent's entry names none.** | A plugin that brings tools needs no word from the agent's entry. The cost: to see what an agent has, you read the entries that offer tools. |
| **The model is in the actor's entry.** | No registry of models. The cost: two agents on one endpoint repeat three lines. |
| **A stop cuts a wait and lets an open ask end.** | A wait writes nothing, so it need not be waited for; an ask that is nearly done should not be thrown away. The cost: the runtime notes whether an actor is being asked, by a wrapper around each actor. |
| **A stop that cuts a wait leaves a thread.** | The dispatcher waits for the log in a thread, which cannot be cut. It ends by itself within a second and its result is thrown away. The cost: the process can take up to a second longer to end. |
| **An actor that is taken away while the runtime runs is asked until the run ends.** | The dispatcher has its actors from its start. Under the kernel the run has ended before any plugin is unmounted, so it does not come up there. |
| **An error that the policy does not name ends the run.** | It is the dispatcher's own rule: such an error is a fault of the program. Under the kernel the task of the runtime's plugin then ends with the error, and the plugin is `failed`. The deployment stops with the error when it runs with `--strict`, as Tinderbox's deployments do ([plugins.md](plugins.md)), or under a supervisor with `give_up: stop`. Without either, the other plugins keep running. |
| **The operator's commands open the log themselves.** | They are for a deployment that does not run. The cost: used on one that runs, a release stops it. Nothing keeps the operator from that but the text of the command. |
| **A token for a role is the right to act as it; no scope is asked.** | Richard, 2026-12-02, of the gate: "Why can't they just mean the same thing? If agents are principals anyway..." A principal that is bound to a role acts as it. The cost: reading a role's turns and sending its messages cannot be given apart. It answers open point 6 and is his to overrule. |
| **To operate takes scopes, handed to the runtime as data** (2026-12-04; before, operators were named on the `runtime` entry). | The runtime reads the gate's `Scopes` and refuses by them; the surface asks the gate. So the two services still do not know each other, and who operates is a grant that is changed while the deployment runs. The cost: every deployment with the app needs a gate, its own or the knowledge server's. |
| **The rules of acting and operating are in the service.** | So the HTTP routes decide nothing, as the knowledge routes do not. |
| **JSON, and no page.** | See the limits. |
| **The state is a plugin of its own, at Richard's word.** | Claude had sketched it so, then proposed a setting of the `runtime` entry in its place, since nothing but the host needs the store. Richard: "Hey, no I think it should be a plugin ... Please make it one." Another store for the state is another plugin that provides `StateStore`. The cost: one more entry in the file, and a deployment must name one of the two. |
| **A consumer is a port of the runtime, and the bridge attaches to it.** | The routes are in one surface and the bridge is another, and no surface imports another. The other ways were a change of that rule: routes in the bridge, or the HTTP surface importing the bridge. Richard chose this one, 2026-12-03 ("Build it"). The cost: the runtime has one more thing in it, and the port is drawn from the one consumer that there is. |
| **A consumer is named by the id of its entry.** | It is what the operator wrote in the deployment file. The name of the bridge's mark, `host-log`, says which log it is of, and not which consumer it is. The cost: an entry that is renamed is another name to the operator. |
| **`POST /consumers/{name}/rewind` must name its offset.** | An empty request should not apply a whole log again. `Operating.rewind` takes 0 when none is given. |
| **The stream is a plugin of its own, `event-routes`.** | A deployment that wants no stream names none, and one with a feed of its own swaps the step. The cost: one more entry in the file. |
| **The stream is of the log, and waits for no consumer.** | See "What a nudge does not promise". Richard was shown the other way, `?behind=bridge`, and said "Build it" of this one, 2026-12-03. |
| **With `runtime.log:read` a role sees each entry; without it, its own.** | The runtime's rule for a role is that it sees its own record and nothing of another role; the stream keeps it. The cost: a role's offsets have gaps, which say that other entries exist. |
| **No filter by kind or protocol.** | The reader filters. A role's token narrows already. The cost: an operator's reader that wants one kind is sent all. |
| **The web server tells the app before it stops.** | A stream is a request that does not end, and uvicorn waits for an open request for its whole grace. The web server fires `AppClosing`, and the plugin of a stream listens and stops its feed. The cost: whoever serves the app in another way fires it too. |
| **The model of an event is written into the OpenAPI document by hand.** | FastAPI names the model of a streamed item only when the item has no `id`. The cost: a few lines in `rest/events.py`, built from the model `EntryEvent`, so that the two cannot differ. |
| **Loading a protocol into the gate stays the operator's command.** | The runtime and the knowledge service do not know each other. The cost: a deployment with both has the protocol named twice, once in its file and once at `python -m tinderbox.service load`. |

## Known limits

- **The runtime has no limit on open asks.** A start on a log with a thousand owed turns starts a thousand tasks. The plugin `ask-limits` holds them ([limits.md](limits.md)).
- **One event loop, one process.** An actor that computes without awaiting holds every other ask for that long.
- **A browser's own `EventSource` sends no bearer token.** In a deployment that names the plugin `session` it opens the stream by the session cookie ([server.md](server.md), "For a page in a browser", SESSION-2). Without that plugin the stream is read with `fetch`, or by a backend that holds the token.
- **An event can come before the knowledge base has its facts.** See "What a nudge does not promise".
- **A long catch-up is read on the event loop,** a hundred entries at a time, and lets the others run between two batches. A read of the SQLite log is short; a log that is slow to read would hold the loop for that long.
- **A stream outlives its token.** Who is asking is checked when the stream begins: a principal that is unbound from the role, and a token that ends, do not end a stream that is open.
- **No command for a consumer of a deployment that does not run.** A start retries what is set aside. A rewind needs the deployment to run.
- **A rewind takes nothing away.** What the entries make is made again; a fact that a changed mapping does not make any more stays in the knowledge base.
- **No page for a person.** The routes are JSON, and Tinderbox serves no page. A page of a deployment's own signs in by the session cookie ([server.md](server.md), "For a page in a browser"); `tinderbox.actors.form` makes the form of a turn.
- **No scope on a role's own turns.** A token for a role reads that role's turns and sends its messages; there is no way to let a principal read and not send. The scopes on the runtime's nouns are for operating.
- **`GET /turns` reads every turn of the role and gives the first of them.** The limit is not asked of the state store.
- **One document for a protocol name.** Two versions of a protocol cannot run side by side, and a log that has entries of a version that is not loaded is refused by the host.
- **Every role on one host.** See the first choice.
- **What begins an enactment is the deployment's own.** The example has a plugin for it, `deployment.Returns`.
- **`run` writing the plugins' log lines is held by no test.** Under pytest the logging is set up already, and the command then leaves it alone.
- **At `info`, the HTTP client writes a line for each request to the model,** with the address of the endpoint. `--log warning` leaves them out, and with them the line for each message that is sent.
- **No plugin for a tool set that is not the knowledge tools.** A function as a tool is given in code, to a subclass of `AgentRole`.
- **A module of the deployment's own is found from where the command is run.** `desk:carrier` needs `desk.py` where Python looks, so the example is run from its directory; a path in the settings does not have this limit.
