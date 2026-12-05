# Shape: firebox's lifecycle as a state machine for each plugin (G1 with G2)

**Status, 2026-12-05:** the shape, written by Claude on Richard's word ("start with G1 and G2"), and built the same day on his "Yes, build it". It is released as firebox 0.4.0 (commit `bde69bc`, on PyPI), and Tinderbox requires `firebox>=0.4`. Firebox's rules KERNEL-40 to KERNEL-43 and CONFIG-10 are new, and KERNEL-2, KERNEL-5 and KERNEL-9 changed.

What was built differs from the shape below in seven places:

- **A stop unmounts one plugin after another,** in the reverse of the order of mounting, and not side by side. It is one of the orders that the calculus allows, and it keeps a stop's order the same from run to run.
- **A change returns when every plugin that was at rest when the call was made is at rest again.** The shape said "when the kernel is quiet", which would have made a call wait for an unrelated slow `mount`. `Kernel.quiet()` is the wait for the whole kernel.
- **`Kernel.start(strict=True)` exists,** beside `run(strict=True)`, and strictness is checked before any task starts: a strict start that fails has run nothing. Its error's cause is the first plugin's own error.
- **`add` and `apply` no longer raise `Cycle`.** Plugins that need each other in a circle are added and stay inactive, as at a start.
- **`PluginChanged` is fired for `loading` and `unloading` too,** so a listener sees each state.
- **Which group a service is read from follows the declarations.** A group whose plugin declares a service never reads the one above while its own provider is not mounted. With plugins mounted side by side, the older rule ("whichever is mounted") would have made a plugin mount against the service above and again against its own.
- **The log line "provides X for its group, in place of the one above"** follows the declarations as well, for the same reason.

Tinderbox runs on it: 15 of its tests expected a wrong deployment to refuse to start, and they now make a strict start. Kindling shows the two new states.

The shape as it was shown:

Written before anything was built. It follows [the gap analysis](firebox-cordis-gaps.md), G1 and G2. The paper is the authority: arXiv 2608.25512, sections 4.1, 4.2, 4.4 and 5.1.3, read again for this. Where the paper does not reach, because the matter is the host's, the choice is marked as firebox's own.

## One correction to the gap analysis

The gap analysis says that firebox's lifecycle "does not match" Cordis because it makes one change at a time. That is too strong. The calculus is nondeterministic: "the steps are any sequence of rule applications, so a theorem proved over all such sequences holds for every scheduling policy a runtime might adopt" (section 4.2.2). One change at a time is such a policy. Firebox 0.3.0 therefore reaches the states that the calculus allows.

What differs is the implementation of section 5.1.3, and it is observable:

| | Cordis (Algorithm 5) | Firebox 0.3.0 |
|---|---|---|
| Who runs a transition | Each fiber, as a task of its own | One loop for the whole kernel, under a lock |
| A slow `mount` | Delays its own dependents | Delays every change, a supervisor's restart included |
| A `mount` that waits for another change | Works | Deadlocks: the reference lists it as a limitation |
| A start | Entries load concurrently, in no arranged order | One plugin after another, in dependency order |
| States that an operator sees | `INACTIVE`, `LOADING`, `ACTIVE`, `UNLOADING`, `FAILED` | `pending`, `active`, `failed` |

So G1 buys liveness and concurrency, and states that say what is happening. It does not change where a system settles.

## The paper's machine

Four states and six lifecycle rules (section 4.2.2, Figure 1), with the failure extension of section 4.4:

| Rule | From, to | When |
|---|---|---|
| L-Begin | Inactive to Reloading | The target view is not empty: every declared key has an active provider, and the fiber is not retired |
| L-Iter, L-Finish | Reloading to Active | The effect function ran to its end, and the target view did not change meanwhile |
| L-Divert | Reloading to Unloading | The target view changed during the activation. An asynchronous host lets the step in flight land first (section 4.4, "Asynchrony"). |
| L-Leave | Active to Unloading | The target view differs from the committed view. The fiber stops providing at once. |
| L-Unload | Unloading to Inactive | No other installed fiber has committed to this one (the guard). Then the inverses run, last first. |
| Failure | Reloading to Unloading to Inactive, with an error | The effect function raised. The fiber is not tried again until it is revised. |

The orchestrator only inserts and retires (O-Insert, O-Retire, O-Remove). O-Insert refuses a second component that declares a key which another provides.

## The shape in firebox

`_Slot` becomes `_Fiber`. It gains what Algorithm 5 keeps on a fiber, and the kernel-wide loop and lock go.

```python
class State(StrEnum):
    inactive = "inactive"      # was "pending"
    loading = "loading"        # new
    active = "active"
    unloading = "unloading"    # new
    failed = "failed"

class _Fiber:
    group: Group
    id: str
    plugin: Plugin[Any]
    state: State
    retired: bool                        # O-Retire
    error: BaseException | None          # the failure outcome; cleared by a revision
    target: dict[type, Provider] | None  # recomputed by refresh; None is the paper's ⊥
    committed: dict[type, Provider]      # the view that this mount reads, until its last inverse has run
    inertia: asyncio.Task[None] | None   # the transition in flight
    ctx: Context | None

    def refresh(self) -> None: ...       # Algorithm 5, lines 1 to 11
    async def reload(self) -> None: ...  # lines 12 to 23: commit the view, run mount, then compare the target again
    async def unload(self) -> None: ...  # lines 24 to 34: wait for the dependents, run the inverses, then compare again
    async def settled(self) -> None: ... # wait until no transition of this fiber is in flight
```

| Paper | Firebox |
|---|---|
| `notify(ctx, keys)` | `Group._notify(services)`: calls `refresh` on each fiber that needs one of the services in that scope, and returns those fibers |
| `provided(fiber)` | The services that the fiber's mount installed |
| A binding is available only while its provider is `ACTIVE` | As today: a provider that is loading or unloading is not a provider |
| `ctx.use` and its inverse | `Group.add`, and `ctx.group` for children; the inverse retires |
| quiet (Definition 53) | `Kernel.quiet()`: waits until no fiber has a transition in flight |

`mount` is one coroutine, so firebox is an inertial host in the paper's sense: a `mount` that has begun runs to its end, and the fiber then compares its target again.

## What a caller sees

| | 0.3.0 | With G1 and G2 |
|---|---|---|
| `State` | `pending`, `active`, `failed` | `inactive`, `loading`, `active`, `unloading`, `failed` |
| `await group.add(...)`, `remove`, `replace`, `apply` | Return when the change is done | The same: they return when the kernel is quiet again. A second change no longer waits for the first. |
| A start, with a need that no plugin provides | Raises `Unmet` | The plugin is `inactive`. The start's log names it and what it waits for. |
| A start, with a `mount` that raises | The start stops and raises | The plugin is `failed`, and the others run |
| A plugin that declares a service and does not provide it | Raises `NotProvided`, unless it called `ctx.later` | Its dependents wait |
| A dependency cycle | Raises `Cycle` | The plugins stay `inactive`, and the log and `plan` report the cycle |
| Two plugins that provide one service | Raises `Clash` | The same. This is O-Insert's premise. |
| `python -m firebox run --strict` | | New, opt-in: after the start, any plugin that is not `active` ends the run with an error that lists them. This is the old behaviour as an option. |

## Choices that are firebox's own, because the paper does not reach them

1. **`ctx.ready` and tasks.** At a start, the kernel calls the `ready` callbacks and starts the tasks when the start is quiet for the first time. After that, at once, as Koishi does and as 0.3.0 does.
2. **`Status.waits`.** A status still names the services that an inactive plugin waits for.
3. **The order at a stop.** The kernel ends every task first, as today (KERNEL-6). It then retires every plugin, and the guard orders the unloading: a provider after its dependents. Plugins that do not depend on each other unload concurrently.
4. **`ctx.later` stays** as a convenience that returns a `Provision`. It is no longer needed to avoid an error.
5. **Names.** `inactive` replaces `pending`, after the paper.

## What it breaks

- **Firebox's own rules.** KERNEL-2 and KERNEL-5 change (G2). The limitation "a `mount` must not wait for another task that changes the mounted plugins" goes. Tests that expect `Unmet`, `Cycle`, `NotProvided` or a stopped start change to the new rule or move under `--strict`.
- **Tinderbox.** Its rules say of several wrong deployments that they "start nothing". Under the paper's default they start, with the wrong plugin failed. Each such rule either changes or names `--strict`.
- **Kindling.** Its page shows a part's state as text, so it shows the two new states without a change. Its test names `pending` in one place.

## The order of building

1. `_Fiber` with `refresh`, `reload`, `unload`, and `Kernel.quiet`; the lock and the loop removed. The rules KERNEL-22 to KERNEL-39 must pass as they are, apart from the names of the states.
2. G2: the start as insert-all and wait; `Unmet`, `Cycle` and `NotProvided` become reports; `run --strict`; `plan` reports.
3. New rules with tests: two changes at once; a `mount` that waits for another change; a start that mounts independent plugins concurrently; the states `loading` and `unloading` as seen from outside.
4. The reference, the changelog, and a release, 0.4.0, because `State` and the start change.
5. Tinderbox and Kindling on the new release.
