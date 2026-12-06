# Limits on the asks that are open

The plugin `ask-limits` limits how many actors work at the same time: for one role, and for all roles together.

**Status, 2026-12-06:** built by Claude on Richard's word ("Yes, build it"), after the shape in [dispatch-concurrency.md](dispatch-concurrency.md). Richard has not reviewed the rules.

## What it is for

The runtime runs each ask as a task of its own and sets no limit ([runtime.md](runtime.md), "Asks at the same time"). How many asks may be open depends on what the deployment runs on, and Tinderbox does not know that. Richard, 2026-12-05: "the choices are driven by *downstream concerns*. Tinderbox cannot know that the concurrency influences container scheduling in docker."

So a limit is a plugin. This one covers the common case, a number. An application writes its own plugin when its limit depends on something that only the application knows, such as a free container.

## The plugin

```yaml
- id: limits
  name: ask-limits
  config:
    asks: 8                      # actors at work, for all roles together
    roles: {Work/worker: 2}      # actors at work for one role
```

| Setting | Meaning |
|---|---|
| `asks` | How many actors work at the same time, for all roles together. 1 or more. When `asks` is not set, there is no limit for all roles together. |
| `roles` | How many actors work at the same time for one role. A role's name is the protocol's name, a slash, and the role: `Work/worker`. Each number is 1 or more. A role that is not named has no limit of its own. |

A deployment that names no `ask-limits` entry has no limit. An entry with no settings limits nothing.

## How it holds an ask

The plugin registers one listener of `Asking`. `Asking` is the event that the runtime fires around each ask: each listener is called before the actor, and calls `next` to go on to it ([runtime.md](runtime.md), RUNTIME-12). The listener works in three steps:

1. It takes a slot of the ask's role, if the role has a limit. When no slot is free, the ask waits.
2. It takes a slot of the deployment, if `asks` is set. When no slot is free, the ask waits.
3. It goes on to the actor. When the actor has answered or failed, it gives back each slot that it took.

**Order.** Asks that wait for the same slot get it in the order in which they came.

**A role at its limit does not hold another role.** An ask takes its role's slot first, and takes a slot of the deployment only when it has its role's slot. So the asks that wait for a role's slot hold no slot of the deployment.

For example, with `asks: 3` and `roles: {Work/worker: 2}`, five asks of the worker arrive at once. Two workers work, and they hold two of the deployment's three slots. The other three asks wait for the worker's slot and hold nothing, so an ask of another role can begin at once.

**An ask that waits is open, and its actor has not begun.** `runtime.open()` lists it with `begun: false`. A stop cancels it. Nothing was written for it, so its turn is owed: the next run asks it (RUNTIME-16).

**A turn that is asked again takes a slot again.** The second ask of a turn that failed goes through the listener as any other ask does. So does the ask of a parked turn that an operator released.

## A limit of your own

`ask-limits` uses `Asking` and nothing else, so an application's plugin has the same access. A listener holds an ask by waiting before it calls `next`:

```python
class OneContainerEach(Plugin):
    needs = (Runtime,)

    async def mount(self, ctx: Context) -> None:
        ctx.on(Asking, self.held)

    async def held(self, asking: Asking, next: Next[Asking]) -> Any:
        if asking.role != "Work/worker":
            return await next()
        async with self.containers.one() as container:    # the application's own pool; waits until a container is free
            return await next()
```

| Class | What it is |
|---|---|
| `Limits(asks=None, roles=None)` | The listener of `ask-limits`. It needs no kernel: `runtime.events.on(Asking, limits.held)` registers it on a runtime directly. A subclass changes which slots an ask takes by overriding `slots(asking)`. `lift()` ends every limit. |
| `Slots(number)` | A number of slots: `take()` waits when none is free, `give()` hands the slot to whoever waited longest. |
| `AskLimits` | The plugin: it checks the roles, registers `Limits.held`, and lifts the limits when it is unmounted. A subclass changes the listener by overriding `limits()`. |

## Rules

`tests/limits/test_limits.py` has a test for each rule, with the same number.

| Rule | |
|---|---|
| LIMIT-1 | The actors of a role that work at the same time never exceed the role's number. This also holds for a turn that failed and is asked again, and for a parked turn that an operator released. With `asks`, the actors that work at the same time never exceed that number, whatever their roles. Each slot is given back. |
| LIMIT-2 | Asks that wait for a slot begin in the order in which they came. A role at its limit does not hold an ask of another role. A wait that is cancelled gives its place up. |
| LIMIT-3 | When the plugin is unmounted while the deployment runs, the asks that it held go on, and nothing is limited from then on. |
| LIMIT-4 | The settings are checked: a limit below 1 is refused when the entry is read, and a role that the runtime does not have is refused when the plugin is mounted. With no settings, no ask is held. |

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| **Tinderbox ships this plugin.** | A number for each role is what most deployments need, and the plugin shows that `Asking` is enough to build a limit. *The other way:* ship none, and leave every limit to the application. |
| **The role's slot is taken before the deployment's.** | A role at its limit then holds nothing that another role needs. The cost: an ask that has its role's slot and waits for the deployment's keeps the role's slot meanwhile. |
| **Unmounting lifts the limits.** | After the unmount the kernel has removed the listener, so a new ask is not limited. An ask that the plugin already held would otherwise still wait for an actor to finish, behind asks that came later. The cost: for a moment after the unmount, more actors work than the number allowed. |
| **The numbers are fixed at the mount.** | When an entry's settings change, firebox unmounts the plugin and mounts it again. That lifts the old limits and makes new ones. |

## What it does not do

- **It does not limit a rate or a cost.** It counts actors at work, and knows nothing of tokens or of requests in a minute.
- **It does not choose among roles.** Asks get a slot in the order in which they came; there is no priority.
- **It does not decide which turn is asked.** A lane is one role in one enactment, and the dispatcher gives a lane one ask at a time ([host.md](host.md), "Lanes"). The plugin only makes an ask wait before its actor begins.
- **It does not count across processes.** The slots are in the process of the deployment.
