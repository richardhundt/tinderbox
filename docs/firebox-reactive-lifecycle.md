# Scope: plugins in firebox that wait for their services

**Status, 2026-12-04:** scoped by Claude on Richard's word, checked against the paper, and built on his "yes, build it". It was released as firebox 0.2.0 the same day. Firebox's rules KERNEL-22 to KERNEL-28 describe what was built, and its reference has the section "Changing a running group".

What was built differs from the scope below in five places:

- **A plugin of a group also waits at a start.** When its service is mounted after its group, the kernel mounts the plugin once the service is provided (KERNEL-22). Before, its `ctx.get` raised.
- **`ctx.home`** is the group that a plugin is in, so that a plugin can change the plugins beside it.
- **`ctx.get` returns the service that the plugin was mounted against** until the plugin is unmounted (KERNEL-27). The paper calls this the committed view.
- **A plugin can remove itself from its own task** (KERNEL-24).
- **Choice 1 was revised the same day.** Richard pointed out that a removal can leave a plugin whose need nobody declares, a state that a start would reject. The rule is now uniform: a plugin whose service has no provider is pending, and `add` and `replace` no longer raise `Unmet`. A start still raises `Unmet`, before it mounts anything, for a deployment that would leave a plugin pending.
- **`plan` prints nothing new.** Under choice 1 no plugin waits at a start, so there is nothing for `plan` to report.

Choice 5 is carried out: the parts that are out are issues 3 to 9 of `richardhundt/firebox` on GitHub, and issues 1 and 2 hold two decisions of the same day (`plan` prints settings; the kernel checks `group` entries before it mounts anything).

**Status, 2026-12-05:** issues 1 and 2 are in firebox 0.2.0. Issues 3 and 5 to 9 were built and released as firebox 0.3.0, and issue 4 (replacing a module whose source changed) is closed as not planned. Issue 10 is open: `apply` replaces a whole group when one plugin inside it changed. Firebox's reference describes what was built, and its section "Compared with Cordis" lists each departure from Cordis with its reason.

This document is about firebox (`~/Code/firebox`). It is kept here because firebox has no place for proposals yet. It can move into the firebox repository if it should be public.

What Richard said:

- "Scope the change to close the parity gap with Cordis."
- "It seems problematic that a plugin cannot wait for a service."
- "I'm sure the Cordis authors had a good reason for designing their kernel that way."

## What Cordis does

I read two files of Cordis's core at the head of its `main` branch, `packages/core/src/fiber.ts` and `packages/core/src/reflect.ts`. I read these parts of the paper (arXiv 2608.25512, version 1): sections 1, 3.2, 4.1, 4.2, 4.4, 5.1.3, 5.2.1 and 6.5, and the paragraph on Erlang in 7.3. I did not read the metatheory of section 4.3.

Cordis runs each component in a *fiber*. A fiber has a state, and the state follows the services that the component injects:

| Event | What the fiber does |
|---|---|
| Every injected service is available | The fiber loads: Cordis calls the component, and the fiber becomes active. |
| An injected service goes away | The fiber unloads: Cordis disposes its effects, and the fiber goes back to pending. It does not fail. |
| An injected service is replaced by another implementation | The fiber unloads and then loads again. |
| The component raises while it loads | The fiber is marked as failed, and Cordis logs the error. The other fibers keep running. |
| The component's configuration changes | The fiber restarts, unless a listener updates it in place. |

Three details matter for firebox:

- **A service exists only while its provider is active.** `ctx.provide` is itself a revertible effect. When a provider becomes active, Cordis re-checks every fiber that injects that service.
- **A provider waits for its dependents.** When a provider unloads, its dependents unload first, because they may still use the service during their own teardown.
- **Nothing is resolved in advance.** There is no start order. The order emerges as services become available. A component whose service never arrives stays pending for ever, and that is not an error.

## Why Cordis is built that way

The paper states the reason in section 1.

- **Static composition is not enough for systems that change while they run.** The paper's two examples are plugin systems and agent harnesses that modify their own components (1.2).
- **The usual substitute is coarse.** An operating system gives revertible effects at the granularity of a process, and a container orchestrator gives managed dependencies at the granularity of a service. Both work by restarting. A restart discards the state of the process, and neither mechanism can express a dependency between two components in one address space (1.2.3). Richard's comparison with a control plane is the paper's own.
- **Dependencies change identity at runtime.** A dependency can appear, disappear, or come to be provided by a different component (1.1). Reactive coeffects are the rule that keeps a component consistent with its declared requirements through all three (3.2).

Five points of the paper shape the design below:

| Point | Where | What it means for firebox |
|---|---|---|
| A component declares what it provides as well as what it needs, and a key has one possible provider. | Definition 48, rule O-Insert | Firebox already has this: `provides` on the class, and `Clash`. |
| A dependency cycle leaves its components inactive for ever, and a runtime can report it from the declarations alone. | 6.5 | Firebox keeps raising `Cycle`. The same argument supports raising `Unmet` for a need that nobody declares (choice 1). |
| Deactivation has two steps. The provider first stops providing, then waits until every dependent has deactivated, and only then reverts its own effects. A dependent can therefore still read the service during its own teardown. | 4.2.2, Theorem 70 | The kernel deactivates dependents before their provider. |
| A component that raises while it activates reverts what it built and records the error. It is not retried until it is revised, and the failure does not reach its parent or its siblings. | 4.4, "Failure" | A plugin that fails at runtime becomes `failed` and stays so until it is replaced. |
| A change of configuration is a revision: retire the fiber, let it deactivate, remove it, and insert it again under the same name. The dependents follow by themselves. | 4.4, "Configuration" | `group.replace(id, plugin)`. |

**On self-healing.** The paper sets Cordis against Erlang's supervisors: OTP recovers from a fault by restarting a supervised process, and Cordis reverts effects instead (7.3). So the model heals in one direction only. When a provider comes back, its dependents activate again by themselves. A failed component is not restarted by itself. A supervisor that restarts failed plugins by some policy can be written as a plugin on top of `replace`: the kernel provides the mechanism, and the policy stays outside.

## The gap

| Cordis | Firebox today |
|---|---|
| A component loads when its injected services are available, unloads when one goes away, and reloads when one is replaced. | The kernel resolves the mount order of a group once. A need that no plugin provides raises `Unmet` before the group mounts (KERNEL-2). |
| A single component can be added and removed while the system runs. | Only a whole group can be mounted and stopped (KERNEL-19). Plugins inside a running group cannot be added or removed. |
| Each component has a state that others can observe: pending, loading, active, failed, disposed. | A plugin has no state. A group is either started or not. |
| A component that fails is marked and logged, and the rest keeps running. | A `mount` that fails stops the start: the kernel unmounts everything and raises the error (KERNEL-5). |
| A provider unloads after its dependents. | The kernel unmounts in the reverse of the mount order, which gives the same result for a fixed set of plugins. |
| A configuration change restarts one component. | Not built. A changed deployment file needs a restart of the process. |
| The loader reconciles a changed file and replaces changed modules. | Not built. |

So "a plugin cannot wait for a service" is one symptom of a larger difference: firebox fixes the membership of a group when the group mounts. Waiting only becomes useful once a service can appear later, and in firebox a service can appear later only if a plugin can be added later.

## What firebox would gain

- **A deployment can change without a restart.** One plugin can be added, removed or replaced, and the plugins that depend on it follow.
- **A failing plugin does not have to take the deployment down.** Its dependents wait, and the rest runs.
- **The README's opening becomes true.** It claims reactive coeffects and the replacement of a component without downtime. Today both claims hold only for whole groups.

## What it would cost

- **The kernel grows.** `kernel.py` has 373 lines and no state machine. Cordis's `fiber.ts` is several hundred lines of state machine, and most of its subtlety is in the cases where a second change arrives while the first is still in progress. A smaller design is possible in firebox, because firebox mounts plugins one after the other, but it will still be the most intricate part of the kernel.
- **Three design choices of firebox are reversed or weakened.** The reference lists them under "Design choices": the mount order is resolved before anything mounts, a deployment that cannot work is rejected whole, and a task starts only after every plugin is mounted.
- **Failing loudly needs care.** In Cordis a misspelled dependency is a component that silently never starts. Firebox can do better, because a plugin declares what it provides on its class. Choice 1 below is about that.

## Proposed scope

Build the reactive lifecycle for single plugins inside a group. Leave configuration reconciliation and module replacement for later.

### The model

| Part | What it does |
|---|---|
| **State** | Each plugin of a group is `pending`, `active` or `failed`. `group.states()` returns the state of each plugin, with the services that a pending plugin waits for. |
| **Available service** | A service is available in a group while an active plugin of that group provides it, or while it is available in the group above. |
| **Activation** | The kernel mounts a pending plugin when every service in its `needs` is available. |
| **Deactivation** | When a service stops being available, the kernel unmounts every active plugin that needs it, dependents first, and those plugins become pending. Their tasks end first, with the grace period. |
| **`await group.add(id, plugin)`** | Adds a plugin to a running group. The kernel mounts it if its needs are available, and then mounts the pending plugins that were waiting for its services. It raises `Unmet`, `Clash` or `Cycle` before it changes anything, by the same rules as a start. |
| **Failure at runtime** | A plugin whose `mount` raises after the start becomes `failed`. The kernel undoes what the plugin did, logs the error, and keeps running. The plugin is not mounted again until it is replaced. |
| **`await group.remove(id)`** | Deactivates the plugins that depend on this plugin, then unmounts it and takes it out of the group. |
| **`await group.replace(id, plugin)`** | Removes and adds under the same id, so that the dependents are mounted again with the new services. Replacing a plugin with itself restarts it, and clears a failure. |

### What stays the same

- **A deployment file that works today behaves the same.** At start, the kernel mounts plugins in the listed order, and skips ahead to a plugin whose needs are met. For a set of plugins that can all be satisfied, this is the dependency order that KERNEL-1 describes.
- **The three phases of a start.** The kernel mounts every plugin that can be mounted, then calls the `ctx.ready` callbacks, then starts the tasks.
- **A plugin that becomes active later** has its `ctx.ready` callbacks called and its tasks started at once. This is the rule that a group mounted at runtime follows today (KERNEL-19).
- **Groups.** A group is still mounted by a plugin and stopped with it. A group's plugins get the lifecycle too.
- **`needs` and `provides` on the class, and `ctx.provide` in `mount`.** A plugin that does not provide what it declared still raises `NotProvided`.

### What changes in the rules

| Rule | Change |
|---|---|
| KERNEL-2 | `Unmet` no longer covers every unmet need. Which needs it covers is choice 1. `Clash` and `Cycle` are still raised before the group mounts. |
| KERNEL-5 | Applies to the start. What a failing `mount` does at runtime is choice 2. |
| KERNEL-6 | `run` must not end because the kernel itself ended the task of a plugin that it deactivated. |
| New rules | One for each row of the model above, each with a test of the same number. |
| Limitations | "Plugins inside a running group cannot be added or removed" goes. The README's "does not hot-swap individual plugins" goes. |

### What is out, and comes later

Each of these is a part of Cordis that the scope above does not cover. None of them is needed for a plugin to wait for a service.

- **Reconciling a changed deployment file** against a running kernel. It would use `add`, `remove` and `replace`.
- **Replacing a module whose source changed.**
- **A provider that provides or withdraws a service after it has mounted.**
- **Updating a plugin's settings in place**, without a restart of that plugin.
- **Reading a service through a waterfall**, `ctx.intercept`, and events about the framework itself. The reference already lists these three as not built.

## The choices that are Richard's

| # | Choice | My recommendation | The other way | What the other way costs |
|---|---|---|---|---|
| 1 | What an unmet need does at start | Raise `Unmet` when no plugin of the group or of a group above *declares* that it provides the service. Wait when a plugin declares it and is not active. | Always wait, as Cordis does. | A misspelled or forgotten dependency becomes a plugin that never starts, with a log line as the only sign. |
| 2 | What a failing `mount` does | At start, stop the start and raise, as today. At runtime, mark the plugin as failed, log the error, and keep running. | Mark and continue at start too, as Cordis does. | A deployment can come up half-working. |
| 3 | How a caller learns a plugin's state | `group.states()` and one log line for each change. | A typed event for each change as well. | The first event that the kernel itself fires. Nothing in scope needs it. |
| 4 | Whether a plugin can declare a need as optional | No. A plugin that can work without a service does not list it in `needs`. | Add optional needs. | A second kind of declaration, and `ctx.get` returning nothing. |
| 5 | Where the proposal and the later parts are tracked | Issues in firebox's GitHub repository, one for each part listed as out. | This document only. | The later parts have no place of their own. |

Creating issues in a public repository is an action that I take only on Richard's word.

## Done means

- [ ] Every row of the model has a rule in firebox's reference and a test of the same number.
- [ ] A deployment that starts today starts in the same order, and firebox's existing tests pass unchanged, apart from the rules listed above.
- [ ] A test adds a provider to a running group and shows that a pending plugin mounts, has its `ctx.ready` callback called and its task started.
- [ ] A test removes a provider and shows that its dependents end their tasks and unmount first, become pending, and mount again when a provider is added.
- [ ] A test shows that `run` keeps running when the kernel deactivates a plugin with a task.
- [ ] `plan` prints the plugins that would wait, with the services that they wait for.
- [ ] The reference's "Compared with Cordis" table and its "Design choices" and "Limitations" sections say what is now true.
- [ ] Tinderbox and Kindling pass on the new firebox.
