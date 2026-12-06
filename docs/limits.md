# Concurrency limits

The `concurrency-limits` plugin (`tinderbox.limits:ConcurrencyLimits`) caps how many actors execute concurrently, both per role and across all roles combined.

## Purpose

The runtime executes each actor dispatch in its own `asyncio` task with no built-in concurrency limit (see [runtime.md](runtime.md)). The right concurrency cap is driven by downstream deployment concerns—such as Docker container scheduling or model endpoint capacity—which Tinderbox cannot know.

Concurrency limiting therefore lives in a plugin. `concurrency-limits` handles numeric caps. An application can write its own plugin if concurrency depends on application-specific resources such as an available container.

## Plugin configuration

```yaml
- id: limits
  name: concurrency-limits
  config:
    max_concurrent: 8            # maximum concurrent actor invocations across all roles
    roles: {Work/worker: 2}      # maximum concurrent actor invocations for one role
```

| Config field | Description |
|---|---|
| `max_concurrent` | Maximum number of actors executing simultaneously across all roles. Must be an integer >= 1. If omitted or `None`, there is no global cap. |
| `roles` | Per-role concurrency caps keyed by protocol-qualified role name (`Protocol/role`, e.g., `Work/worker`). Each cap must be an integer >= 1. Unlisted roles have no per-role cap. |

A deployment without `concurrency-limits` runs with unbounded concurrency. An entry with neither `max_concurrent` nor `roles` imposes no limit.

## How dispatches are gated

`ConcurrencyLimits` registers one listener on `Dispatching`, the `Around` waterfall event that the runtime fires around every actor dispatch: each listener runs before the actor and invokes `next()` to proceed ([runtime.md](runtime.md), `RUNTIME-12`). `Limits.wrap` gates each dispatch in three steps:

1. Acquire a slot for the dispatch's role, if that role has a configured cap. If none is free, wait.
2. Acquire a global deployment slot, if `max_concurrent` is set. If none is free, wait.
3. Call `next()` to run the actor. In a `finally` block, release every acquired slot in reverse order whether the actor returns, raises, or is cancelled.

**FIFO ordering.** Dispatches waiting on the same `Slots` semaphore acquire slots strictly in arrival order.

**A saturated role does not block other roles.** Because `Limits.wrap` acquires the role slot before the global slot, dispatches queued on a role's cap do not hold global slots.

For example, with `max_concurrent: 3` and `roles: {Work/worker: 2}`, suppose five `Work/worker` dispatches arrive together. Two workers run and hold two of the three global slots. The remaining three `Work/worker` dispatches wait on the role cap and hold no global slot, so a dispatch for another role can acquire the third global slot and start immediately.

**Queued dispatches remain active but unstarted.** While waiting for a slot, a dispatch appears in `runtime.active_dispatches()` with `begun: False`. Stopping the runtime cancels waiting dispatches; because nothing was written to the log, their turns remain pending and are dispatched on the next run (`RUNTIME-16`).

**Retries and releases re-acquire slots.** A retry of a failed turn and the re-dispatch of a released parked turn both pass through `Dispatching` and acquire slots like any initial dispatch.

## Writing a custom limit plugin

`concurrency-limits` depends only on the `Dispatching` event, so application plugins have identical capabilities. A custom listener gates a dispatch by awaiting its resource before calling `next()`:

```python
class OneContainerEach(Plugin):
    needs = (Runtime,)

    async def mount(self, ctx: Context) -> None:
        ctx.on(Dispatching, self.gate)

    async def gate(self, dispatching: Dispatching, next: Next[Dispatching]) -> Any:
        if dispatching.role != "Work/worker":
            return await next()
        async with self.containers.one() as container:    # application-managed pool; waits until a container is free
            return await next()
```

| Class | Role |
|---|---|
| `Limits(max_concurrent=None, roles=None)` | `Dispatching` listener used by `concurrency-limits`. Can also be registered directly without the kernel via `runtime.events.on(Dispatching, limits.wrap)`. Override `slots(dispatching)` in a subclass to customize which `Slots` instances an invocation acquires and in what order. Call `close()` to remove all caps and release waiting dispatches. |
| `Slots(limit)` | FIFO async semaphore: `acquire()` waits in arrival order when all slots are in use, `release()` hands a slot directly to the longest-waiting caller, `waiting()` returns the current queue length, and `close()` removes the cap and wakes all waiters. |
| `LimitsConfig` | Pydantic `PluginConfig` validating `max_concurrent` and `roles` (each >= 1). |
| `ConcurrencyLimits` | Firebox plugin (`needs = (Runtime,)`): validates configured role names against the runtime on mount, registers `Limits.wrap` on `Dispatching`, and defers `Limits.close` on unmount. Override `limits()` in a subclass to customize `Limits` construction. |

## Rules

`tests/limits/test_limits.py` contains a test for each rule with the matching number.

| Rule | Guarantee |
|---|---|
| LIMIT-1 | Concurrent actor invocations for any role never exceed that role's configured cap, including retries of failed turns and re-dispatches of released parked turns. With `max_concurrent`, total concurrent actor invocations across all roles never exceed that cap. Every acquired slot is always released. |
| LIMIT-2 | Dispatches waiting for a slot start in FIFO arrival order. A role at its cap does not block dispatches for other roles. Cancelling a waiting dispatch removes it from the queue and forfeits its position. |
| LIMIT-3 | Unmounting `ConcurrencyLimits` while the deployment is running releases all currently waiting dispatches (`close()`) and removes all concurrency limits from that point forward. |
| LIMIT-4 | Configuration is validated: any limit below 1 is rejected when config is parsed, and any role not registered on the runtime is rejected when the plugin mounts. With no limits configured, no dispatch is held. |

## Design choices

| Choice | Rationale and trade-off |
|---|---|
| **Ship `concurrency-limits` as a built-in plugin.** | Numeric per-role and global caps cover most deployments and demonstrate that `Dispatching` is sufficient for custom concurrency control. *Alternative:* ship no plugin and require every application to write its own. |
| **Acquire the role slot before the global slot.** | Prevents a saturated role from starving other roles of global capacity. *Trade-off:* a dispatch that holds a role slot while waiting for a global slot keeps that role slot occupied until the global slot is granted. |
| **Unmounting calls `close()` and lifts active limits.** | Once unmounted, firebox removes the `Dispatching` listener, so new dispatches run unthrottled; leaving existing waiters blocked would stall earlier dispatches behind newer ones. *Trade-off:* briefly after unmount, more actors may run simultaneously than the previous cap allowed. |
| **Limits are fixed at mount time.** | Changing config causes firebox to unmount and remount the plugin, releasing the old limits and creating fresh `Slots` instances for the new configuration. |

## Out of scope

- **Rate and cost limiting.** `concurrency-limits` bounds concurrent actor executions only; it tracks neither token usage nor requests per minute.
- **Role prioritization.** Waiting dispatches are served strictly in FIFO order without priority queues.
- **Single-flight turn scheduling.** The dispatcher guarantees at most one active invocation per `TurnKey` ([host.md](host.md), "Single-flight dispatch"). This plugin only delays a dispatch before its actor begins.
- **Cross-process coordination.** Slot counts are tracked in memory within a single deployment process.
