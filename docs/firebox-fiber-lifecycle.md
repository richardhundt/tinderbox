# Design note: per-plugin fiber state machine (G1 with G2)

**Status, 2026-12-05:** designed and implemented for G1 and G2, and released in firebox 0.4.0 (commit `bde69bc`, on PyPI); Tinderbox now requires `firebox>=0.4`. Firebox added rules KERNEL-40 through KERNEL-43 and CONFIG-10, and updated KERNEL-2, KERNEL-5, and KERNEL-9.

The final implementation differs from the design below in seven places:

- **Shutdown unmounts plugins sequentially,** in reverse mount order, rather than concurrently. The calculus allows any valid topological order, and sequential teardown keeps shutdown ordering deterministic across runs.
- **Mutations return once every plugin that was idle when the call began is idle again.** The original design said "when the kernel is quiet", which would have forced unrelated calls to wait for a slow `mount`. `Kernel.quiet()` remains available to wait for the entire kernel.
- **`Kernel.start(strict=True)` exists alongside `run(strict=True)`,** and strictness is checked before any task starts so a failing strict start runs nothing. Its raised error chains the first failing plugin's exception as its cause.
- **`add` and `apply` no longer raise `Cycle`.** Mutually dependent plugins are added and stay inactive, matching startup behaviour.
- **`PluginChanged` fires for `loading` and `unloading` as well,** so listeners observe every state transition.
- **Group service resolution follows `provides` declarations.** A group with a plugin declaring a service never falls back to a parent group's provider while its own provider is unmounted. Under concurrent mounting, the older rule ("whichever is mounted") would have mounted a plugin against the parent's service and immediately remounted it against the group's own.
- **The log line `"provides X for its group, in place of the one above"`** likewise follows declarations, for the same reason.

Tinderbox runs on 0.4.0: 15 of its tests expected invalid deployments to fail startup and were updated to use a strict start. Kindling displays the two new states.

---

*The design note as originally presented before implementation:*

Follows [firebox-cordis-gaps.md](firebox-cordis-gaps.md), G1 and G2. The Cordis paper is the authority: arXiv 2608.25512, sections 4.1, 4.2, 4.4, and 5.1.3, re-read for this design. Where the paper does not specify host-level details, those choices are marked as firebox's own.

## Correction to the gap analysis

The gap analysis stated that firebox's lifecycle "does not match" Cordis because it processes one change at a time. That wording was too strong. The calculus is nondeterministic: "the steps are any sequence of rule applications, so a theorem proved over all such sequences holds for every scheduling policy a runtime might adopt" (section 4.2.2). Serializing changes is a valid scheduling policy, so firebox 0.3.0 reaches only states the calculus permits.

The observable difference is with the concurrent implementation in section 5.1.3:

| | Cordis (Algorithm 5) | Firebox 0.3.0 |
|---|---|---|
| Who executes transitions | Each fiber, in its own task | One kernel-wide loop under a lock |
| A slow `mount` | Delays only its own dependents | Delays every change, including supervisor restarts |
| A `mount` awaiting another mutation | Succeeds | Deadlocks (documented limitation in the reference) |
| Startup | Entries load concurrently in no fixed order | Sequential, in dependency order |
| States visible to operators | `INACTIVE`, `LOADING`, `ACTIVE`, `UNLOADING`, `FAILED` | `pending`, `active`, `failed` |

G1 therefore buys liveness, concurrency, and finer-grained observable states; it does not change where a system settles.

## The paper's state machine

Four states and six lifecycle rules (section 4.2.2, Figure 1), plus the failure extension from section 4.4:

| Rule | Transition | Condition |
|---|---|---|
| L-Begin | Inactive → Reloading | The target view is non-empty: every declared key has an active provider and the fiber is not retired |
| L-Iter, L-Finish | Reloading → Active | The effect function finished and the target view did not change in the meantime |
| L-Divert | Reloading → Unloading | The target view changed during activation. An asynchronous host lets the in-flight step complete first (section 4.4, "Asynchrony"). |
| L-Leave | Active → Unloading | The target view differs from the committed view. The fiber immediately stops providing its keys. |
| L-Unload | Unloading → Inactive | No other installed fiber holds a committed reference to this one (the guard). Inverses then run in LIFO order. |
| Failure | Reloading → Unloading → Inactive (with error) | The effect function raised. The fiber is not retried until revised. |

The orchestrator only inserts and retires fibers (O-Insert, O-Retire, O-Remove). O-Insert rejects a second component declaring a key already provided by another.

## Design in firebox

`_Slot` becomes `_Fiber`, holding the per-fiber fields of Algorithm 5. The kernel-wide loop and lock are removed.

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
    error: BaseException | None          # failure outcome; cleared by revision
    target: dict[type, Provider] | None  # recomputed by refresh; None is the paper's ⊥
    committed: dict[type, Provider]      # view read by this mount until its last inverse completes
    inertia: asyncio.Task[None] | None   # in-flight transition task
    ctx: Context | None

    def refresh(self) -> None: ...       # Algorithm 5, lines 1 to 11
    async def reload(self) -> None: ...  # lines 12 to 23: commit view, run mount, then re-check target
    async def unload(self) -> None: ...  # lines 24 to 34: wait for dependents, run inverses, then re-check
    async def settled(self) -> None: ... # wait until no transition is in flight for this fiber
```

| Paper | Firebox |
|---|---|
| `notify(ctx, keys)` | `Group._notify(services)`: calls `refresh` on every fiber needing any of those services in scope and returns those fibers |
| `provided(fiber)` | The services installed by the fiber's `mount` |
| A binding is available only while its provider is `ACTIVE` | Unchanged: a loading or unloading provider does not expose bindings |
| `ctx.use` and its inverse | `Group.add`, and `ctx.group` for child groups; the inverse retires |
| quiet (Definition 53) | `Kernel.quiet()`: waits until no fiber has an in-flight transition |

Because `mount` is a single coroutine, firebox is an inertial host in the paper's sense: a started `mount` runs to completion before the fiber re-compares its target view.

## Caller-visible changes

| | Firebox 0.3.0 | With G1 and G2 |
|---|---|---|
| `State` | `pending`, `active`, `failed` | `inactive`, `loading`, `active`, `unloading`, `failed` |
| `await group.add(...)`, `remove`, `replace`, `apply` | Return when the mutation completes | Same: return when the kernel is quiet again, without blocking concurrent mutations |
| Startup with an unsatisfied dependency | Raises `Unmet` | Plugin stays `inactive`; startup logs name the plugin and its missing services |
| Startup with a raising `mount` | Aborts startup and raises | Plugin becomes `failed`; all other plugins continue running |
| Plugin declaring a service without providing it | Raises `NotProvided` unless `ctx.later` was called | Dependents simply wait |
| Dependency cycle | Raises `Cycle` | Involved plugins stay `inactive`; startup logs and `plan` report the cycle |
| Two plugins providing the same service | Raises `Clash` | Unchanged (O-Insert premise) |
| `python -m firebox run --strict` | — | New opt-in flag: if any plugin is not `active` after startup, aborts with an error listing them (preserves the old behaviour as an option) |

## Firebox-specific choices (outside the paper)

1. **`ctx.ready` and tasks.** During startup, the kernel invokes `ready` callbacks and starts tasks once the kernel first reaches quiet. Afterwards, both run immediately on activation, matching Koishi and firebox 0.3.0.
2. **`Status.waits`.** Status reports continue to list the services an inactive plugin is waiting for.
3. **Shutdown order.** The kernel stops all tasks first (KERNEL-6), then retires all plugins. The unload guard orders teardown so providers unload after their dependents, while independent plugins unload concurrently.
4. **`ctx.later` remains** as a convenience returning a `Provision`, though it is no longer needed to prevent an error.
5. **State naming.** `inactive` replaces `pending`, matching the paper.

## Breaking changes

- **Firebox rules.** KERNEL-2 and KERNEL-5 change (G2). The limitation "a `mount` must not wait for another task that changes the mounted plugins" is removed. Tests expecting `Unmet`, `Cycle`, `NotProvided`, or startup failure are updated to the new rules or moved under `--strict`.
- **Tinderbox.** Several rules state that invalid deployments "start nothing". Under the Cordis default, they start with the bad plugin marked `failed`. Each affected rule either updates or specifies `--strict`.
- **Kindling.** The UI displays plugin state as text, so the two new states appear automatically. One test references `pending` and needs updating.

## Build plan

1. Implement `_Fiber` (`refresh`, `reload`, `unload`) and `Kernel.quiet`; remove the lock and serialized loop. Verify KERNEL-22 through KERNEL-39 pass apart from renamed states.
2. Implement G2: insert-all-and-wait startup; turn `Unmet`, `Cycle`, and `NotProvided` into reports; add `run --strict` and `plan` reporting.
3. Add rules and tests for concurrent mutations, a `mount` awaiting another mutation, concurrent startup of independent plugins, and external observation of `loading` and `unloading`.
4. Update the reference and changelog, and release 0.4.0 (breaking changes to `State` and startup).
5. Update Tinderbox and Kindling to 0.4.0.
