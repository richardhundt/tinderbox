# Design note: separating turn scheduling from concurrent dispatch

**Status, 2026-12-06:** implemented. This document preserves the original design shape; the last section lists what was built differently. Several identifiers were later renamed when finalized: `Dispatcher.due()` → `Dispatcher.pending()`, `Due` → `PendingDispatch`, `Asked` → `DispatchResult`, lane key → `TurnKey`, and `ask-limits` / `Limits` / `asks` → `concurrency-limits` / `ConcurrencyLimits` / `max_concurrent`. The authoritative references are [host.md](host.md) ("Single-flight dispatch"), [runtime.md](runtime.md) ("Concurrent dispatch"), and [limits.md](limits.md); where they differ from this design note, the references govern.

**Revision history:** the first version of this design (2026-12-05) placed both task management and concurrency limits inside the host's dispatcher. Three architectural considerations motivated moving task spawning and limits out of the host.

## Why

**Enactments should run concurrently.** A Kindling task maps to an enactment (mirroring `knap`'s per-task workflows), and nothing in a protocol couples two enactments together. Previously, enactments waited on each other only because a single loop in the host dispatched one actor, awaited its response, and only then dispatched the next ([host.md](host.md), "Known limits": "No two asks at the same time").

**Concurrency limits are a downstream concern.** Effective concurrency bounds depend on application-level constraints that Tinderbox cannot know—for example, container scheduling limits in Docker for an application like Kindling. Concurrency policy should therefore be controlled by application plugins rather than hard-coded in core.

**The host cannot reach the kernel.** Because the host is a standalone package rather than a plugin, `Dispatcher.run` has no access to the kernel's event and signaling machinery. The runtime plugin wraps the host and does have kernel access, so spawning `asyncio` tasks belongs in the runtime rather than inside the dispatcher.

## The boundary

Previously, the dispatcher combined two responsibilities in one loop. This design separates them.

| Responsibility | Previously | Proposed |
|---|---|---|
| Decide which turn is due: read the log, track dispatched turns, schedule retries, park failures | The host's dispatcher | The host's dispatcher, and nothing else |
| Execute the dispatch: invoke the actor and await its result | The same loop | The runtime, spawning one `asyncio` task per dispatch |

The host is a standalone package and does not import the kernel. Task spawning therefore belongs in the runtime, which has access to the kernel's events and plugins.

## The model

| Term | Meaning |
|---|---|
| Lane | One role in one enactment — for example, `Work/worker` in task T-1. This matches the dispatcher's existing turn key. |
| Dispatch (ask) | One invocation of a lane's actor with its current turn, as before. |

1. **Dispatches on different lanes run concurrently.** Two tasks are two enactments, so their workers run side by side. The worker and the workshop of one task are separate lanes as well.
2. **Each lane allows at most one in-flight dispatch at a time.** If a lane's record changes while its dispatch is in flight, the role is dispatched again once after that dispatch finishes.
3. **Tinderbox imposes no default concurrency limit.** Enactments are independent in the protocol model. Controlling how many dispatches run simultaneously is left to plugins.

**The engine already guarantees safety.** The host validates every submitted message against the current record. Any message that is no longer enabled by the time it arrives is rejected, as before.

## The proposed API shape

```python
# tinderbox.host: a state machine over the log. No asyncio tasks are created here.

class Due(TypedDict):
    """A turn ready for dispatch: its turn payload, triggering offset, and attempt count."""
    turn: Turn
    cause: int | None
    attempt: int


class Dispatcher:
    async def due(self, *, idle: float | None = 0.0) -> AsyncGenerator[Due]:
        """Yield each due turn once, whenever its lane is free."""

    async def answered(self, due: Due) -> Asked:
        """Invoke the lane's actor and record the outcome via `ended` or `failed`."""

    def ended(self, due: Due, transaction: Any) -> Asked:
        """Submit the actor's transaction with its cause and attempt, and free the lane."""

    async def failed(self, due: Due, error: Exception) -> Asked:
        """Apply the retry policy (schedule retry or park and escalate) and free the lane.
        Unclassified faults are re-raised."""

    async def run(self, *, idle: float | None = 0.0) -> AsyncGenerator[Asked]:
        """Sequential driver: call `answered` for each turn from `due`. For hosts without a runtime."""


# tinderbox.runtime: the kernel side.

class Runtime:
    async def run(self) -> None:
        """Consume each due turn and execute its dispatch in its own asyncio task."""

    def open(self) -> list[Open]:
        """Return currently in-flight dispatches: lane, attempt, start time, and whether the actor has started."""
```

The runtime's loop replaces the sequential loop that previously awaited finished dispatches:

```python
async for due in dispatcher.due(idle=self.idle):
    self._open.add(asyncio.create_task(self._work(due)))    # Asking, the actor, then ended or failed; then AskEnded
```

| Component | Behaviour |
|---|---|
| `due` | Reads the log in order, as before, and yields a turn whenever it is due and its lane is free, marking the lane busy. It checks the same three sources in the same priority order: turns released by an operator or unblocked by an actor registering, turns whose retry delay has elapsed, and new log entries. |
| Busy lane | If a busy lane becomes due again while a dispatch is in flight, it is marked once. When the lane becomes free, it is yielded again if its record changed. |
| `ended` and `failed` | Preserves the post-actor logic of `_ask`: envelope metadata (`cause`, `attempt`), retry policy, parking, and unclassified faults. |
| `answered` | Executes one complete dispatch: invokes the lane's actor, then calls `ended` or `failed`. Used by both `Dispatcher.run` and `Runtime.run`. |
| `Dispatcher.run` | A five-line sequential driver that dispatches one turn at a time. Examples without a runtime continue using it, and DISP-1 through DISP-25 continue to hold verbatim. |
| Runtime dispatch task | Calls `answered`, then emits `AskEnded`, matching the earlier loop's per-dispatch notification. |
| `Asking` | Remains a waterfall event wrapping each dispatch (RUNTIME-12). A listener that awaits inside `Asking` now blocks only its own dispatch, not others. This is the extension point for all concurrency limits. |
| Shutdown | The runtime stops pulling new turns from `due`. It cancels any in-flight dispatch whose actor has not yet started (those waiting inside an `Asking` listener), leaving those turns pending. It waits for dispatches whose actors are actively running, matching the previous single-dispatch shutdown behaviour (RUNTIME-5). |
| Unclassified fault | Ends the run and re-raises the error, as before (RUNTIME-8). Other in-flight dispatches are cancelled, and their turns remain pending since nothing was written for them. |
| No locks required | Everything runs on a single event loop. A dispatch yields control only while awaiting its actor, so two dispatches never access the host or log concurrently. A synchronous function actor still blocks the event loop while it executes. |

**Pull generator instead of pushed events.** `due` acts as the event stream, pulled by the runtime rather than pushed by the host. Pulling keeps the host decoupled from the kernel: it requires no callback into unknown caller code, and the runtime controls backpressure by pulling the next due turn when ready.

## Limits as a plugin

A concurrency limit holds a dispatch inside an `Asking` listener until a slot is available. An application plugin can enforce limits using domain knowledge that Tinderbox lacks:

| Limit | What enforces it |
|---|---|
| At most two concurrent dispatches for a role | A counter |
| Dispatch only when a container is available | Kindling: its plugin acquires or starts the container in the same listener |
| At most eight concurrent requests to one model endpoint | The operator or deployment sizing the endpoint |

**Tinderbox ships one built-in plugin for the common case:**

```yaml
- id: limits
  name: ask-limits
  config:
    asks: 8                      # open asks, for all roles together
    roles: {Work/worker: 2}      # open asks of one role
```

This plugin is implemented purely on `Asking`, using no privileged access unavailable to application plugins — proving that the extension seam is sufficient. A deployment that omits this plugin has no concurrency limit.

## Proposed rules for tests

| Rule | Statement |
|---|---|
| DISP-26 | `due` yields each due turn once, with its triggering offset (`cause`) and attempt number, in the order turns become due. |
| DISP-27 | A lane is yielded at most once until `ended` or `failed` is called. If its record changes while in flight, the turn is yielded again once after completion, regardless of how many entries modified the record. |
| DISP-28 | `ended` and `failed` preserve full dispatch semantics: submitting the message with its envelope, scheduling retries, parking and escalating failures, and propagating unclassified faults. |
| DISP-29 | `run` dispatches one turn at a time using `due` and `answered`. DISP-1 through DISP-25 continue to hold as written. |
| RUNTIME-13 | The runtime runs each dispatch in its own `asyncio` task. Dispatches for different enactments of the same role, and for different roles of the same enactment, run concurrently. The runtime enforces no limit of its own. |
| RUNTIME-14 | An `Asking` listener that waits blocks only its own dispatch; all other dispatches proceed. |
| RUNTIME-15 | Shutdown stops pulling new turns, cancels dispatches whose actors have not started, and completes once all active actors finish. Cancelled dispatches leave their turns pending. |
| RUNTIME-16 | An unclassified fault ends the run and is re-raised. Other in-flight dispatches are cancelled, and their turns remain pending. |
| RUNTIME-17 | `open()` returns each in-flight dispatch with its lane, attempt number, start time, and whether its actor has started. |
| RUNTIME-18 | A message returned after the lane's record changed is validated by the engine as usual: if it is no longer enabled, it is rejected and the role is dispatched again for the updated record. |
| LIMIT-1 | With `ask-limits`, active dispatches for a role never exceed its configured limit, including retries and operator-released turns. |
| LIMIT-2 | Dispatches waiting for a slot start in FIFO order. A role at its per-role limit does not block dispatches for other roles. |
| LIMIT-3 | Unmounting the plugin releases any dispatches waiting on its limits so they proceed immediately. |

## Design choices

1. **A lane is one role in one enactment,** matching the platform's model, so two roles in the same task can work concurrently. *Alternative:* one dispatch per enactment at a time, which is simpler to reason about.
2. **`run` remains in the host as the sequential driver.** This keeps the standalone host simple and preserves its existing rules verbatim. The runtime serves as the concurrent driver; concurrency strategy is not the host's concern.
3. **Tinderbox ships the `ask-limits` plugin.** *Alternative:* ship no limit plugin and leave all concurrency limiting to downstream applications.
4. **Shutdown cancels dispatches that have not reached their actor.** Otherwise, a plugin holding queued dispatches would stall shutdown until the kernel's grace period expired.
5. **`open()` lives on `Runtime`,** because the runtime owns the tasks. An HTTP endpoint for it is outside this design's scope.

## Impact on existing components

- **[host.md](host.md):** remove the known limit "No two asks at the same time". Scope the statement "The dispatcher asks one turn at a time in the order of the log" specifically to `run`.
- **Runtime state:** replace the single "ask is open" flag with a set of active tasks.
- **Trajectories, events, and retry policies:** already keyed by turn. Tests will confirm they behave correctly under concurrent dispatches.
- **Standalone examples (triage and two returns-desk scripts):** use `Dispatcher.run` and require no changes.
- **Kindling:** running two workers concurrently means making concurrent calls into its MCP server (Tinderbox's test MCP-3 already tests concurrent MCP calls). Kindling's own plugin can hold worker dispatches until a container is free and start the container inside the `Asking` listener.

## Out of scope

- Multi-process or distributed actor execution: everything runs in one event loop.
- Concurrent execution of blocking actors: a synchronous function that blocks for a minute still blocks the event loop for a minute.
- Cross-enactment message ordering: the log records entries in the order dispatches complete.

## What was built differently

| In this design note | As built | Why |
|---|---|---|
| RUNTIME-13 to RUNTIME-18 | RUNTIME-14 to RUNTIME-19, in the same order | RUNTIME-13 was already assigned to the model-request and tool-call waterfalls (numbering error in the original note). |
| `answered(due) -> Asked` | Returns `None` if the role loses its actor between `due` and invocation | Such a turn is not dispatched; it stays pending until an actor registers. |
| No API for cancelled dispatches | `Dispatcher.dropped(due)`, and rule DISP-30 | Shutdown and faults cancel in-flight dispatches. The dispatcher must learn that the lane is free and the turn is still pending, so `dropped` is a public method alongside `ended` and `failed`. |
| Fault cancels "the other open asks" | Cancels only dispatches that have not finished submitting; a dispatch whose message is already in the log and whose `AskEnded` listeners are running is allowed to finish | Ensures that dispatch's trajectory receives its completion event. |
| No mention of errors in the runtime's own step | An exception raised by `Runtime.asked` ends the run and is re-raised, just like an unclassified fault (RUNTIME-17) | Previously that step ran in the main loop and ended the run; inside a spawned task the error would otherwise have been swallowed. |
| LIMIT-1 referred to "the open asks of a role" | Scoped to "the actors of a role that work" | A dispatch waiting for a slot is also in flight (`runtime.open()` lists it with `begun: false`). |
| LIMIT-1 to LIMIT-3 | Added LIMIT-4: validates configuration | Limits below 1 and unknown roles are rejected. |
| Only the `ask-limits` plugin | Separated into a kernel-free `Limits` listener class and an `AskLimits` plugin that registers it | Allows testing rules directly against a runtime and lets applications subclass either. |
| "Tests will confirm [trajectories, events, and retry policies] hold under concurrent dispatches" | Confirmed: 407 of Tinderbox's 408 existing tests passed unchanged | The single change was ROLE-5, where a stuck carrier previously blocked all returns; it now asserts that two returns stall while the third proceeds. |
| Original API names (`due`, `Due`, `Asked`, lane key, `ask-limits` / `Limits` / `asks`) | Finalized names: `Dispatcher.pending()`, `PendingDispatch`, `DispatchResult`, `TurnKey`, and `concurrency-limits` / `ConcurrencyLimits` / `max_concurrent` (see [host.md](host.md), "Single-flight dispatch") | Renamed for standard engineering vocabulary after the initial build. |

**Not covered by automated tests:** no test runs two LLM agents concurrently against a live model endpoint, and Kindling's container-limiting plugin has not been written yet.
