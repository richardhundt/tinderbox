# Design note: run lifetime and shutdown triggers (G7)

**Status, 2026-12-05:** designed and implemented for G7 in firebox commit `008375e`, released in firebox 0.6.0. The "As built" section at the end records minor differences and the impact on Tinderbox. Follows [firebox-cordis-gaps.md](firebox-cordis-gaps.md), G7. Reference paper: arXiv 2608.25512. The other half of G7 — updating the `ctx.ready` guidance — already landed in firebox's reference (commit `e85f448`) and is outside this note.

## What the paper specifies

The paper defines no `run` loop, no task primitive, and no system termination rule. Three passages are relevant:

| Passage | Content |
|---|---|
| Section 3.1 (and the overall model) | Long-lived work is modelled as an effect paired with an inverse (e.g., starting a listening server, paired with closing it). A component remains active from load completion until disposal; nothing monitors whether background work "has ended". |
| Section 4.4, "Failure" | A failure "stays on the fiber rather than propagating to its parent, leaving siblings running". Failed fibers are not retried until revised. |
| Sections 5 and 6 | Silent on OS signals, shutdown, and process lifetime. A Cordis application runs as long as its host process lives. |

Run lifetime therefore sits at the boundary with the host environment, where departures from Cordis are expected because run semantics depend on how the kernel embeds into a host process. Even so, the paper sets the direction: a component finishing or failing does not shut down the entire system.

## Where firebox 0.5.0 stands

`Kernel.run` starts the kernel, waits, and shuts it down. Currently, the wait ends under these conditions:

| Event | Behaviour in 0.5.0 |
|---|---|
| A task started during startup exits cleanly | Run ends and `run` returns. |
| A task from a plugin mounted after startup exits cleanly | No effect. |
| A task raises and no `PluginFailed` listener handles it | Run ends and `run` raises the error. |
| A `mount` raises after startup | No effect on the run; plugin becomes `failed` (KERNEL-26). |
| No plugin spawns a task during startup | `run` raises `NothingToRun`. |
| The kernel stops the last remaining task (e.g., via `remove`) | `run` raises `NothingToRun`. |
| A plugin calls `ctx.home.fail(error)` | Run ends and `run` raises the error. |
| `SIGINT` under `python -m firebox run` | Clean unmount, exit code 0. |
| `SIGTERM` under `python -m firebox run` | Immediate process termination; nothing unmounts. |

**The rule "run until a startup task ends" breaks down in a dynamic kernel.** Inherited from the initial static kernel, it already suffers from inconsistencies:

- A plugin waiting on a service at startup spawns its task later, so that task is never watched.
- A replaced plugin spawns a fresh task that is not watched either: once `hmr`, `supervisor`, or `SIGHUP` replaces a web server, its task exiting no longer stops the run.
- The reference documents two resulting caveats: "`run` watches only the tasks that exist when the kernel finishes starting" and "A task that ends without an error is not a failure".

**Missing `SIGTERM` handling is a standalone bug.** Process supervisors (systemd, Docker, Kubernetes) terminate processes with `SIGTERM`. Currently that bypasses all teardown inverses: stores are not closed and tasks are not asked to stop.

## Design

```python
class Group:
    def finish(self) -> None:
        """End ``Kernel.run`` cleanly: unmount all plugins and return from ``run``.
        Called by a plugin when a finite deployment has completed its work
        (``ctx.home.finish()``). A no-op outside ``Kernel.run``."""

    def fail(self, error: BaseException) -> None: ...   # unchanged


class Kernel(Group):
    async def run(self, *, strict: bool = False) -> None:
        """Start the kernel, wait until the run ends, and unmount everything."""
```

| Event | Proposed behaviour |
|---|---|
| Any task exits cleanly (regardless of when it started) | No effect; plugin stays active. |
| A task raises | Plugin becomes `failed` and `PluginFailed` fires as before. If unhandled, the plugin stays failed while siblings keep running. |
| A `mount` raises after startup | Unchanged: plugin becomes `failed`. |
| Any plugin fails during a **`strict`** run with no listener handling it | Run ends and `run` raises the error (covers both tasks and `mount`). |
| No plugin has a task | `run` simply waits. `NothingToRun` is removed. |
| A plugin calls `ctx.home.finish()` | Run ends cleanly and `run` returns. |
| A plugin calls `ctx.home.fail(error)` | Unchanged: run ends and raises. |
| `SIGINT` or `SIGTERM` under `python -m firebox run` | Clean unmount, exit code 0. |
| Caller cancels the task awaiting `run` | Unchanged: clean unmount. |

Exactly five triggers end a run: `finish()`, `fail()`, `SIGINT`/`SIGTERM` under the CLI, task cancellation, and (when `strict=True`) an unhandled plugin failure.

## Firebox-specific choices

All five choices lie outside the paper (which has no `run`):

1. **Failed plugins do not terminate the run by default.** Extends section 4.4's failure isolation from `mount` to tasks. *Trade-off:* a deployment whose sole server fails stays alive serving nothing (visible in logs and `states()`, though not to an external process manager). Deployments that want fail-fast exit pass `--strict` or configure `supervisor` with `give_up: stop`.
2. **`strict` unifies fail-fast behaviour into one rule.** Previously `strict` checked only startup while task errors always aborted runs. Under the unified rule, `strict` requires all plugins to be active at startup *and* aborts the run on any subsequent unhandled failure (from either `mount` or a task).
3. **Remove `NothingToRun`.** In Cordis, a kernel whose plugins operate purely through effects (without background tasks) is completely normal. *Trade-off:* a deployment with no active work waits silently until stopped; `plan` shows what it mounts.
4. **Add `finish()` as the clean counterpart to `fail(error)`.** Finite batch deployments that previously exited when their task returned now explicitly call `ctx.home.finish()`.
5. **Handle `SIGTERM` identically to `SIGINT` in the CLI.** No change on platforms without event-loop signal handlers (Windows).

## Removals

- `NothingToRun`, the watched-task set, and the post-mutation check for zero remaining tasks.
- The two reference limitations quoted above.
- One special case in `supervisor`: with `give_up: stop`, it previously called `fail` for failed mounts while relying on the kernel default for failed tasks; it now calls `fail` uniformly.

The source is expected to get slightly shorter.

## Breaking changes

| Affected area | Required change |
|---|---|
| Self-terminating deployments | Must call `ctx.home.finish()` when done — firebox's `greeter` example (run in CI) and Tinderbox's `returns` plugin in the returns-desk example (plus its `kernel.run()` test). |
| Callers expecting `run` to raise on task failure | Pass `strict=True`. (Not yet counted across Tinderbox's test suite.) |
| Code catching `NothingToRun` | Exception removed; update firebox's three tests for it. |
| Rules | KERNEL-6, KERNEL-28, and KERNEL-34 statements change. |

Kindling stops deployments with `SIGINT` and runs a supervisor with `give_up: leave`, so it should need no changes.

## Build plan

1. Implement `finish()`, update task-exit and runtime `strict` semantics, and update tests for KERNEL-6, KERNEL-28, and KERNEL-34.
2. Add `SIGTERM` handling to the CLI with a subprocess signal test.
3. Update `supervisor`, the `greeter` example, the reference, and the changelog.
4. Update Tinderbox's returns-desk example and any affected tests.

## As built

Everything in the design was built as specified. KERNEL-6, KERNEL-28, and KERNEL-34 were updated and CONFIG-14 was added.

| Difference from design | Implemented behaviour |
|---|---|
| Expected source size reduction | Net +2 lines across firebox source and example (63 added, 61 removed): deletions were offset by the `SIGTERM` handler and expanded docstrings. |
| Subprocess `SIGTERM` test | Tests both `SIGTERM` and `SIGINT` in separate subprocesses, verifying exit code 0 and clean plugin unmount (CONFIG-14). |
| Affected Tinderbox tests | No Tinderbox test relied on `run` raising for a task failure; three tests ended a run by stopping the web server and were updated to call `kernel.finish()`. |

### Impact on Tinderbox

- **The returns-desk example explicitly ends its run.** Its `Returns` plugin calls `ctx.home.finish()` once all returns complete, and `ctx.home.fail(error)` if a turn is parked, instead of returning or raising from its task.
- **Faults no longer abort deployments by default.** Unclassified dispatcher errors and unwritable bridge stores fail their plugin's task; the plugin becomes `failed` while other plugins keep running unless `--strict` is passed or `supervisor` is configured with `give_up: stop`. Documented in [runtime.md](runtime.md), [bridge.md](bridge.md), and [plugins.md](plugins.md).
- **Tinderbox's documented CLI command and examples use `--strict`**, preserving fail-fast behaviour for examples and example tests. [plugins.md](plugins.md) documents `--strict`. Kindling is an application rather than an example and keeps its `supervisor` with `give_up: leave`.
- **uvicorn intercepts signals while serving.** `uvicorn.Server.serve` installs its own `SIGINT` and `SIGTERM` handlers, shuts down the server, and re-raises the signal afterward. Previously, the server task exiting ended the run directly; now the re-raised signal reaches firebox's CLI handler and ends the run cleanly. Kindling's suite stops deployments via `SIGINT`, exercising this path.
