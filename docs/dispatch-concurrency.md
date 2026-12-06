# Shape: the host says which turn is due, and the runtime runs each ask as a task

**Status, 2026-12-06:** built by Claude on Richard's word ("Yes, build it"). This document is the shape as Richard read it, and its last section says what was built differently. The references are [host.md](host.md) ("Lanes"), [runtime.md](runtime.md) ("Asks at the same time") and [limits.md](limits.md); where they differ from this shape, they are right. Richard has not reviewed the rules.

**Before it was built:** the shape was rewritten by Claude on Richard's word ("Yes, rewrite it"). The first version, of 2026-12-05, put the tasks and the limits inside the host's dispatcher. Richard's three points changed it, and they are quoted below.

## Why

**Enactments should run side by side.** Richard, 2026-12-05: "Wait, so a Task is not an enactment? Each task had its own workflow in `knap` so you could have them run concurrently." A task of Kindling is an enactment, and nothing in a protocol ties two enactments together. What makes them wait for each other is one loop in the host that asks one actor, waits for its answer, and only then asks the next ([host.md](host.md), "Known limits": "No two asks at the same time"). That was Claude's simplification in this rebuild.

**A limit is a downstream concern.** Richard: "it's not clear to me to what extent a plugin shipped by an application like `kindling` can change this behavior. That would inform what the defaults should be and whether or not it is `tinderbox` concern [...] In this case, the choices are driven by *downstream concerns*. Tinderbox cannot know that the concurrency influences container scheduling in docker."

**The host cannot reach the kernel.** Richard: "The host is not a plugin [...] That means from the `Dispatcher.run` you cannot use the kernel's event and signaling machinery. The host is wrapped by the runtime, which is a plugin. That puts the host at a disadvantage. So it would seem that you'd want to spawn asyncio tasks [...] Wouldn't you be able to emit an event from the dispatcher to the runtime to spawn a task, instead of returning a generator?"

## The cut

The dispatcher has two jobs today, in one loop. This shape separates them.

| Job | Where it is today | Where it goes |
|---|---|---|
| Decide which turn is due: read the log, remember what was asked, keep the time of a turn that failed, park | The host's dispatcher | The host's dispatcher, and it does nothing else |
| Run the ask: call the actor and wait for it | The same loop | The runtime, as one `asyncio` task for each ask |

The host is a piece and imports no kernel. So the tasks belong to the runtime, where the kernel's events and the plugins are.

## The model

| Term | Meaning |
|---|---|
| A lane | One role in one enactment: `Work/worker` in the task T-1. It is the dispatcher's existing key for a turn. |
| An ask | One call of a lane's actor with its turn, as today. |

1. **Asks of different lanes are open at the same time.** Two tasks are two enactments, so their workers work side by side. The worker and the workshop of one task are two lanes too.
2. **A lane has one ask at a time.** When its record changes while its ask is open, the role is asked again after that ask, once.
3. **Tinderbox sets no limit.** Enactments are independent in the protocol's own model. How many asks may be open is for a plugin to say.

**The engine already makes this safe.** The host checks each message against the record when it is submitted. A message that is no longer enabled by then is not accepted, as today.

## The shape

```python
# tinderbox.host: a state machine over the log.  No task is made here.

class Due(TypedDict):
    """A turn that is due: what the actor is asked with, what caused it, and which ask of it this is."""
    turn: Turn
    cause: int | None
    attempt: int


class Dispatcher:
    async def due(self, *, idle: float | None = 0.0) -> AsyncGenerator[Due]:
        """Give each turn that is due, once, when its lane is free."""

    async def answered(self, due: Due) -> Asked:
        """Ask the lane's actor, and record what came of it: `ended` or `failed`."""

    def ended(self, due: Due, transaction: Any) -> Asked:
        """Submit what the actor gave, with its cause and its attempt, and free the lane."""

    async def failed(self, due: Due, error: Exception) -> Asked:
        """By the policy: ask again later, or park and tell the operator.  Free the lane.
        A fault that nobody takes is raised again."""

    async def run(self, *, idle: float | None = 0.0) -> AsyncGenerator[Asked]:
        """One ask at a time: `answered` for each turn of `due`.  For a host with no runtime."""


# tinderbox.runtime: the kernel's side.

class Runtime:
    async def run(self) -> None:
        """Take each due turn and run its ask as a task of its own."""

    def open(self) -> list[Open]:
        """The asks that are open now: the lane, the attempt, since when, and whether the actor has begun."""
```

The runtime's loop, in place of the one that reads finished asks today:

```python
async for due in dispatcher.due(idle=self.idle):
    self._open.add(asyncio.create_task(self._work(due)))    # Asking, the actor, then ended or failed; then AskEnded
```

| Piece | What it does |
|---|---|
| `due` | Reads the log in its order, as today, and gives a turn out when it is due and its lane is free. It marks the lane as taken. The sources are the same three, in the same order: a turn that an operator released or that an actor's arrival made owed, a turn whose time to be asked again has come, and the entries of the log. |
| A lane that is taken | A turn of that lane that becomes due meanwhile is remembered, once. It is given out when the lane is free again, if the record changed. |
| `ended` and `failed` | What `_ask` does today after the actor returns or raises, unchanged: the envelope with the cause and the attempt, the policy, the parking, the fault. |
| `answered` | The whole of one ask: it calls the lane's actor, then `ended` or `failed`. Both drivers use it. |
| `run`, in the host | A driver of five lines that asks one turn at a time. The examples that have no runtime use it, and every rule from DISP-1 to DISP-25 holds for it as written. |
| The runtime's task for an ask | Calls `answered`, then tells the listeners of `AskEnded`, as today's loop does for each ask. |
| `Asking` | Still a waterfall around each ask (RUNTIME-12). A listener that waits now holds its own ask and no other. This is the seam for every limit. |
| A stop | The runtime takes no further due turn. It cancels each ask whose actor has not begun: such an ask only waits in a listener, and its turn is owed. It waits for each ask whose actor works, as it waits for the one open ask today (RUNTIME-5). |
| A fault that nobody takes | Ends the run and is raised, as today (RUNTIME-8). The other open asks are cancelled, and their turns are owed: nothing was written for them. |
| No lock | One event loop. An ask gives way only while its actor waits, so the host and the log are never touched by two asks at once. An actor that is a plain function still holds the loop while it runs. |

**On an event in place of a generator.** `due` is that event, pulled by the runtime and not pushed at it. The pull keeps the host a piece: it needs no callback into code that it does not know. The runtime sets the pace, because it takes the next due turn when it wants one.

## Limits are a plugin

A limit holds an ask in a listener of `Asking` until the ask may begin. A plugin of an application can do this with what it alone knows:

| Limit | Who knows what it needs |
|---|---|
| At most two asks of a role at once | A counter |
| Only when a container is free | Kindling: its plugin starts the ask's container in that same listener |
| At most eight conversations at one model endpoint | Whoever sized the endpoint |

**Tinderbox ships one such plugin, for the common case:**

```yaml
- id: limits
  name: ask-limits
  config:
    asks: 8                      # open asks, for all roles together
    roles: {Work/worker: 2}      # open asks of one role
```

It is written on `Asking` alone, with no access that an application's plugin lacks. So it also shows that the seam is enough. A deployment that names no such entry has no limit.

## Rules that the tests would hold

| Rule | |
|---|---|
| DISP-26 | `due` gives each due turn once, with its cause and the number of its ask, in the order in which turns become due. |
| DISP-27 | A lane is given out once until it is ended or failed. A record that changes meanwhile has the turn given again after that, once, whatever the number of entries that changed it. |
| DISP-28 | `ended` and `failed` do what an ask did: the message with its envelope, the wait and the next ask, the parking and the telling, the fault. |
| DISP-29 | `run` asks one turn at a time on `due` and `answered`. Every rule from DISP-1 to DISP-25 holds as it is written. |
| RUNTIME-13 | The runtime runs each ask as a task of its own. Asks of two enactments of one role, and of two roles of one enactment, are open at the same time. It has no limit of its own. |
| RUNTIME-14 | A listener of `Asking` that waits holds its own ask, and every other ask goes on. |
| RUNTIME-15 | A stop takes no further turn, cancels each ask whose actor has not begun, and ends when each ask whose actor works has ended. A cancelled ask's turn is owed. |
| RUNTIME-16 | A fault that nobody takes ends the run and is raised. The other open asks are cancelled, and their turns are owed. |
| RUNTIME-17 | `open()` names each open ask with its lane, its attempt, since when, and whether its actor has begun. |
| RUNTIME-18 | A message that an ask gives after its record changed is checked by the engine as any other: one that is no longer enabled is not accepted, and the role is asked for the new record. |
| LIMIT-1 | With the plugin `ask-limits`, the open asks of a role never exceed its number, also for a turn that is asked again and for one that an operator released. |
| LIMIT-2 | Asks that wait for a slot begin in the order in which they came. A role at its limit does not hold an ask of another role. |
| LIMIT-3 | When the plugin is unmounted, the asks that it held go on. |

## Choices that are mine

1. **A lane is a role in an enactment,** as on the platform. So two roles of one task can work at the same time. *The other way:* one ask for each enactment at a time, which is simpler to reason about.
2. **`run` stays in the host as the sequential driver.** The host by itself is then simple and its old rules hold word for word. The runtime is the concurrent driver. The two differ in how asks are run, which is not the host's concern.
3. **Tinderbox ships the plugin `ask-limits`.** *The other way:* ship none, and leave every limit to the application.
4. **A stop cancels an ask that has not reached its actor.** Without this, a plugin that holds asks would hold a stop until the kernel's grace ran out.
5. **`open()` is on the runtime,** because the runtime has the tasks. A route for it over HTTP is not part of this shape.

## What it changes for what is built

- **[host.md](host.md):** the known limit "No two asks at the same time" goes. The sentence "The dispatcher asks one turn at a time in the order of the log" becomes a statement about `run`.
- **The runtime's one flag for "an ask is open"** becomes the set of open tasks.
- **The trajectory, the events and the retry policy** are keyed by the turn already. The tests will show whether that holds with several asks open.
- **The three examples with no runtime** (triage, and two of the returns desk) use `run` and do not change.
- **Kindling:** two workers at once means two calls into its MCP server at once. Tinderbox's test MCP-3 already makes calls at the same time. Kindling's own plugin would hold an ask of the worker until a container is free, and start that container.

## What it does not do

- It does not run an actor in another process or on another machine. It is one event loop.
- It does not make a blocking actor concurrent. A function that computes for a minute holds the loop for a minute.
- It does not order the messages of different enactments. The log gives one order, in which the asks ended.

## What was built differently

| In the shape | As built | Why |
|---|---|---|
| RUNTIME-13 to RUNTIME-18 | RUNTIME-14 to RUNTIME-19, in the same order | RUNTIME-13 was taken already, by the waterfalls around a model request and a tool call. Claude's mistake in the shape. |
| `answered(due) -> Asked` | It returns `None` when the role has lost its actor between `due` and the ask. | Such a turn is not asked. It is owed until an actor comes. |
| No word on an ask that is cancelled | `Dispatcher.dropped(due)`, and the rule DISP-30 | A stop and a fault cancel asks. The dispatcher has to learn that the lane is free and the turn is owed, so this is a public method beside `ended` and `failed`. |
| A fault cancels "the other open asks" | It cancels each other ask that has not ended. An ask whose message is in the log, and whose `AskEnded` listeners are still being told, is left to finish. | The trajectory of that ask gets its end. |
| Nothing on an error of the runtime's own step | An error that `Runtime.asked` raises ends the run and is raised, as a fault does (RUNTIME-17). | Before, that step ran in the one loop and its error ended the run. In a task of its own the error would have been lost. |
| LIMIT-1 says "the open asks of a role" | It says "the actors of a role that work". | An ask that waits for a slot is open too: `runtime.open()` lists it with `begun: false`. |
| LIMIT-1 to LIMIT-3 | LIMIT-4 added: the settings are checked | A limit below 1 and a role that is not there are refused. |
| The plugin `ask-limits` only | A class `Limits`, which is the listener with no kernel, and the plugin `AskLimits` that registers it | The rules are tested on a runtime directly, and an application can subclass either. |
| "The tests will show whether [the trajectory, the events and the retry policy] hold with several asks open" | They hold: Tinderbox's 408 earlier tests pass unchanged but one. | The one is ROLE-5, which had a stuck carrier hold every return; it now asserts that two returns are stuck and the third goes on. |

**What a test of the shape does not cover:** no test runs two agents against a model at the same time, and Kindling's own plugin for a container is not written.
