# Shape: what ends a run (G7)

**Status, 2026-12-05:** the shape, written by Claude on Richard's word ("Continue with G7"). Built the same day on his "Yes, build it": firebox commit `008375e`, released in firebox 0.6.0. "As built" at the end lists what differs and what it means for Tinderbox. It follows [the gap analysis](firebox-cordis-gaps.md), G7. The paper is arXiv 2608.25512. The other half of G7, the guidance on `ctx.ready`, is already in firebox's reference (commit `e85f448`) and is not part of this shape.

## What the paper has

The paper has no `run`, no tasks and no rule that ends a system. Three passages bear on the question:

| Passage | What it says |
|---|---|
| Section 3.1, and the whole model | Work that lasts is an effect with an inverse. An example of mine: a server that listens, with the inverse that closes it. A component is active from the end of its loading until it is disposed. Nothing in the model watches whether the work "has ended". |
| Section 4.4, "Failure" | A failure "stays on the fiber rather than propagating to its parent, leaving siblings running". A failed fiber is not retried until it is revised. |
| Sections 5 and 6 | Nothing on signals, on shutdown, or on the process. A Cordis application runs for as long as its host process does. |

So the question is at the boundary with the host. Richard's rule for firebox allows a departure there: "departures are always opt-in or additional, or at the boundary like G7 which depends on embedding the kernel into a host environment". The paper still gives a direction: a component's work that ends, or fails, does not end the system.

## Where firebox stands

`Kernel.run` starts the kernel, waits, and stops it. Today these things end the wait:

| What happens | Today |
|---|---|
| A task that the kernel started during its start ends by itself, without an error | The run ends, and `run` returns. |
| A task of a plugin that was mounted after the start ends by itself | Nothing. |
| A task ends with an error, and no listener of `PluginFailed` takes responsibility | The run ends, and `run` raises the error. |
| A `mount` raises while the kernel runs | Nothing ends: the plugin is `failed` (KERNEL-26). |
| No plugin has a task at the start | `run` raises `NothingToRun`. |
| The kernel ended every task, for example after a `remove`, and none is left | `run` raises `NothingToRun`. |
| A plugin calls `ctx.home.fail(error)` | The run ends, and `run` raises the error. |
| `SIGINT` under `python -m firebox run` | Everything is unmounted, exit code 0. |
| `SIGTERM` under `python -m firebox run` | The process dies at once. Nothing is unmounted. |

**The rule "run until a task from the start ends" no longer fits a kernel whose plugins come and go.** It comes from the first kernel, whose set of plugins was fixed at the start, and it already has exceptions:

- A plugin that waits for a service at the start gets its task later, and that task is not watched.
- A plugin that is replaced gets a new task, and that task is not watched either. After the `hmr` plugin, the `supervisor` plugin or `SIGHUP` has replaced a web server once, the end of its task no longer ends the run.
- The reference lists two limitations for these cases: "`run` watches only the tasks that exist when the kernel finishes starting", and "A task that ends without an error is not a failure".

**`SIGTERM` is a defect of its own.** A process manager such as systemd, Docker or Kubernetes stops a process with `SIGTERM`. Today that skips every inverse: no store is closed and no task is asked to stop.

## The shape

```python
class Group:
    def finish(self) -> None:
        """End ``Kernel.run`` without an error: everything is unmounted, and
        ``run`` returns.  A plugin whose deployment has done its work calls
        this: ``ctx.home.finish()``.  Without ``Kernel.run``, nothing happens."""

    def fail(self, error: BaseException) -> None: ...   # as today


class Kernel(Group):
    async def run(self, *, strict: bool = False) -> None:
        """Start, wait until the run is ended, and stop."""
```

| What happens | Proposed |
|---|---|
| A task ends by itself, without an error | Nothing, whenever the task was started. The plugin stays active. |
| A task ends with an error | The plugin is `failed`, and the kernel fires `PluginFailed`, as today. When no listener takes responsibility, the plugin stays failed and the other plugins keep running. |
| A `mount` raises while the kernel runs | As today: the plugin is `failed`. |
| A plugin fails while a **strict** run runs, and no listener takes responsibility | The run ends, and `run` raises the plugin's error. This holds for a task and for a `mount`. |
| No plugin has a task | Nothing. `run` waits. `NothingToRun` is removed. |
| A plugin calls `ctx.home.finish()` | The run ends, and `run` returns. |
| A plugin calls `ctx.home.fail(error)` | As today. |
| `SIGINT` or `SIGTERM` under `python -m firebox run` | Everything is unmounted, exit code 0. |
| A program cancels the task that awaits `run` | As today: everything is unmounted. |

So five things end a run: `finish`, `fail`, a signal under the command, a cancellation, and, under `strict`, a failure that no listener takes responsibility for.

## Choices that are firebox's own

All of them are, because the paper has no `run`. The ones that you may want to veto:

1. **By default, a failed plugin does not end the run.** This is the paper's rule for a failure (section 4.4), applied to a task as it already applies to a `mount`. *Cost:* a deployment whose only server has failed keeps running with nothing to serve. The log and `states()` say so, and a process manager does not see it. A deployment that must die instead says `--strict`, or uses the `supervisor` plugin with `give_up: stop`.
2. **`strict` is the opt-in for today's behaviour, and it becomes one rule.** Today `strict` covers the start only, and a task's error ends every run. Proposed: under `strict`, every plugin must be active when the start has finished (as today), and a plugin that fails later ends the run unless a listener takes responsibility. That includes a failed `mount` after the start, which today never ends a run. I prefer one rule to two.
3. **`NothingToRun` goes.** A kernel whose plugins have no tasks is a normal system in the paper's terms: its work is effects. *Cost:* a deployment that someone forgot to give any work waits silently until it is stopped. `plan` shows what a deployment mounts.
4. **`finish()` is new,** as the counterpart of `fail(error)`. A deployment that runs to completion, such as a batch job, used to end because its task ended. Its plugin now calls `finish()` when the work is done.
5. **The command handles `SIGTERM` as it handles `SIGINT`.** On a platform without signal handlers in the event loop (Windows), nothing changes.

## What it removes

- `NothingToRun`, the set of watched tasks, and the check for "no task is left" after a change.
- Two limitations in the reference, quoted above.
- One special case in the `supervisor` plugin. With `give_up: stop` it ends the run with `fail` for a failed `mount`, and it relies on the kernel's default for a failed task. It then calls `fail` in both cases.

I expect the source to get shorter.

## What it breaks

| Who | What changes |
|---|---|
| A deployment that ends by itself | Its plugin must call `ctx.home.finish()`. In firebox that is the `greeter` example, which the CI runs. In Tinderbox it is the `returns` plugin of the returns-desk example, and the test that awaits `kernel.run()` for it. |
| A program that expects `run` to raise when a task fails | It passes `strict=True`. I have not counted such tests in Tinderbox yet. |
| A program that catches `NothingToRun` | The name is gone. firebox has three tests of it. |
| Rules | KERNEL-6, KERNEL-28 and KERNEL-34 change their statements. |

Kindling stops its deployment with `SIGINT` and uses a supervisor with `give_up: leave`, so I expect no change there.

## The order of building

1. `finish`, the new rules for a task that ends, and `strict` during a run, with the tests of KERNEL-6, KERNEL-28 and KERNEL-34 rewritten.
2. `SIGTERM` in the command, with a test that sends the signal to a real process.
3. The `supervisor` plugin, the `greeter` example, the reference and the changelog.
4. Tinderbox: the returns-desk example and whatever its suite shows.

## As built

Everything in "The shape" is built as written. Rules KERNEL-6, KERNEL-28 and KERNEL-34 have new statements, and CONFIG-14 is new.

| Where the build differs from the shape | What it is |
|---|---|
| "I expect the source to get shorter" | It did not. firebox's source and example changed by 63 lines added and 61 removed: the removed code is offset by the `SIGTERM` handler and by longer docstrings. |
| A test that sends `SIGTERM` to a real process | The test sends `SIGTERM` and `SIGINT`, each to a process of its own, and checks the status 0 and that the plugin was unmounted (CONFIG-14). |
| "I have not counted such tests in Tinderbox" | No Tinderbox test expected `run` to raise for a failed task. Three tests ended a run by stopping the web server; they now call `kernel.finish()`. |

### What it means for Tinderbox

- **The returns-desk example ends its own run.** Its `Returns` plugin calls `ctx.home.finish()` when each return is done, and `ctx.home.fail(error)` when a turn is parked. Before, it returned from its task, or raised from it.
- **A fault no longer stops a deployment by default.** An error that the dispatcher's policy does not name, and a store that the bridge cannot write, end the task of their plugin with the error. Under the old rule the deployment then stopped. Now the plugin is `failed` and the others keep running, unless the deployment runs with `--strict` or under a supervisor with `give_up: stop`. [runtime.md](runtime.md), [bridge.md](bridge.md) and [plugins.md](plugins.md) say so now.
- **Tinderbox's documented command and its examples run with `--strict`** (Richard, 2026-12-05: "yes"), so that a fault stops a deployment as before. [plugins.md](plugins.md) says what `--strict` means. The tests that run an example's deployment use a strict run as well. Kindling is an app and not an example, and its deployment is not changed: it uses a supervisor with `give_up: leave`.
- **uvicorn takes the signals while it serves.** `uvicorn.Server.serve` installs its own handlers for `SIGINT` and `SIGTERM`, ends the server, and raises the signal again afterwards. Under the old rule the end of the server's task ended the run by itself. Now the run ends when the signal that uvicorn raises again reaches the command. Kindling's suite stops each deployment with `SIGINT`, so it covers this path.
