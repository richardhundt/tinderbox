# Scope: reactive plugin lifecycle in firebox

**Status, 2026-12-04:** scoped against the Cordis paper and released as firebox 0.2.0 the same day. Rules KERNEL-22 through KERNEL-28 and the reference section "Changing a running group" document the built behaviour.

The implementation differs from the original scope below in six places:

- **Plugins inside a group also wait during startup.** If a required service mounts after the group, the kernel mounts the waiting plugin once the service becomes available (KERNEL-22). Previously, `ctx.get` raised.
- **`ctx.home`** exposes the plugin's enclosing group so a plugin can mutate its siblings.
- **`ctx.get` returns the service instance the plugin was mounted against** for the plugin's entire mounted lifetime (KERNEL-27) — what the paper calls the committed view.
- **A plugin can remove itself from inside its own task** (KERNEL-24).
- **Choice 1 was revised the same day.** Removing a plugin can leave another plugin whose dependency no entry declares—a state startup would have rejected. The rule is now uniform: any plugin missing a provider stays pending, and `add` and `replace` no longer raise `Unmet`. Startup still raises `Unmet` before mounting anything if a deployment would leave a plugin pending.
- **`plan` output did not change.** Under choice 1, no plugin starts pending, so `plan` has nothing extra to report.

Choice 5 was carried out: deferred items were filed as issues 3 through 9 on `richardhundt/firebox`, while issues 1 and 2 recorded two decisions from the same day (having `plan` print settings, and validating `group` entries before mounting).

**Status, 2026-12-05:** issues 1 and 2 shipped in firebox 0.2.0. Issues 3 and 5 through 9 shipped in firebox 0.3.0, and issue 4 (hot module replacement) was initially closed as not planned (later reopened/implemented as G6 in 0.6.0). Issue 10 was opened for `apply` replacing an entire group when a single child changed (later closed in 0.5.0). Firebox's reference documents the built system and its "Compared with Cordis" section records each departure with its rationale.

This document concerns firebox (`~/Code/firebox`). It lives here because firebox does not yet have a directory for design proposals; it can move there if made public.

**Goal:** close the lifecycle parity gap with Cordis so plugins can wait for services rather than failing immediately when a dependency is absent.

## How Cordis works

Based on Cordis's `main` branch (`packages/core/src/fiber.ts` and `packages/core/src/reflect.ts`) and the Cordis paper (arXiv 2608.25512, version 1): sections 1, 3.2, 4.1, 4.2, 4.4, 5.1.3, 5.2.1, and 6.5, plus the Erlang paragraph in section 7.3 (excluding the metatheory in section 4.3).

Cordis runs each component inside a *fiber* whose state tracks its injected services:

| Event | Fiber behaviour |
|---|---|
| All injected services become available | Fiber loads: Cordis invokes the component and marks the fiber active. |
| An injected service disappears | Fiber unloads: Cordis reverts its effects and returns it to pending (not failed). |
| An injected service is replaced by a new provider | Fiber unloads and reloads against the new provider. |
| The component raises during load | Fiber is marked failed and the error is logged; other fibers keep running. |
| The component's configuration changes | Fiber restarts unless an in-place listener handles the update. |

Three details are critical for firebox:

- **A service exists only while its provider is active.** `ctx.provide` is itself a revertible effect. When a provider activates, Cordis re-evaluates every fiber injecting that service.
- **Providers unload only after their dependents.** Dependents deactivate first because they may still use the service during teardown.
- **Nothing is pre-ordered.** Startup order emerges dynamically as services appear. A component whose dependency never arrives remains pending indefinitely without raising an error.

## Why Cordis is designed this way

Section 1 of the paper explains the motivation:

- **Static composition breaks down for self-modifying systems.** The paper cites plugin platforms and agent harnesses that alter their own components at runtime (1.2).
- **Standard substitutes are too coarse.** OS processes give revertible effects at process granularity, and container orchestrators manage dependencies at service granularity. Both recover via restarts that discard in-memory state, and neither models intra-process component dependencies (1.2.3), matching the control-plane framing.
- **Dependencies change identity at runtime.** A dependency can appear, disappear, or switch to a different provider (1.1). Reactive coeffects keep each component consistent with its declared requirements across all three transitions (3.2).

Five specifics from the paper shape the design below:

| Paper principle | Reference | Implication for firebox |
|---|---|---|
| Components declare both needs and provisions; each key has at most one provider. | Definition 48, rule O-Insert | Firebox already has class-level `provides` and `Clash`. |
| Dependency cycles keep components inactive indefinitely, and a runtime can diagnose them from declarations alone. | 6.5 | Firebox keeps raising `Cycle`; the same reasoning supports raising `Unmet` for undeclared dependencies (choice 1). |
| Deactivation has two phases: the provider stops providing first, waits for all dependents to deactivate, and then reverts its own effects so dependents can still use the service during teardown. | 4.2.2, Theorem 70 | The kernel must deactivate dependents before their provider. |
| A component raising during activation reverts partial effects and records the error; it is not retried until revised, and siblings/parents are unaffected. | 4.4, "Failure" | A plugin failing at runtime enters `failed` and stays failed until replaced. |
| Configuration changes are revisions: retire, deactivate, remove, and re-insert under the same ID; dependents react automatically. | 4.4, "Configuration" | `group.replace(id, plugin)`. |

**On self-healing.** Section 7.3 contrasts Cordis with Erlang/OTP supervisors: OTP recovers from faults by restarting supervised processes, whereas Cordis reverts effects. Healing is therefore one-directional: when a provider returns, its dependents reactivate automatically, but a failed component does not restart itself. Restart policies belong in an external supervisor plugin layered over `replace` — mechanism in the kernel, policy outside.

## The parity gap

| Cordis | Firebox (0.1.0) |
|---|---|
| Components load when dependencies appear, unload when one disappears, and reload when one is replaced. | The kernel resolves a group's mount order once; missing providers raise `Unmet` before mounting (KERNEL-2). |
| Individual components can be added and removed at runtime. | Only entire groups can be mounted or stopped (KERNEL-19); plugins inside a running group cannot change. |
| Each component exposes observable state (`pending`, `loading`, `active`, `failed`, `disposed`). | Plugins have no individual state; a group is simply started or stopped. |
| A failing component is marked failed and logged while siblings keep running. | Any failing `mount` aborts startup, unmounts everything, and raises (KERNEL-5). |
| Providers unload after their dependents. | Unmounting reverses the fixed mount order, which matches only for static sets of plugins. |
| Configuration changes restart only affected components. | Not built; config edits require restarting the process. |
| Loader reconciles changed config files and replaces modified modules. | Not built. |

Thus "a plugin cannot wait for a service" is one symptom of a broader limitation: firebox freezes a group's membership at mount time. Waiting becomes meaningful only once plugins (and therefore services) can arrive dynamically.

## Benefits

- **Live reconfiguration without restarts.** Individual plugins can be added, removed, or replaced while dependent plugins react automatically.
- **Fault isolation.** A failing plugin stalls only its dependents rather than bringing down the whole deployment.
- **README accuracy.** Firebox's README already claims reactive coeffects and zero-downtime component replacement; previously those held only at whole-group granularity.

## Costs

- **Kernel complexity.** `kernel.py` is currently 373 lines with no state machine. Cordis's `fiber.ts` is several hundred lines, mostly handling concurrent transitions. Serializing mounts in firebox keeps the initial design smaller, though it will still be the kernel's most intricate subsystem.
- **Reversed static assumptions.** Three documented design choices weaken or invert: pre-computed mount order, all-or-nothing deployment validation, and starting tasks only after every plugin is mounted.
- **Fail-loud diagnostics.** In Cordis, a misspelled dependency silently stalls a component forever. Because firebox plugins declare `provides` on their classes, firebox can diagnose missing providers earlier (see choice 1).

## Proposed scope

Implement the reactive lifecycle for individual plugins inside a group. Defer config-file reconciliation and hot module replacement.

### Lifecycle model

| Concept | Behaviour |
|---|---|
| **State** | Each plugin in a group is `pending`, `active`, or `failed`. `group.states()` reports every plugin's state plus the missing services any pending plugin awaits. |
| **Service availability** | A service is available in a group while an active plugin in that group provides it, or while it is available in an ancestor group. |
| **Activation** | The kernel mounts a pending plugin once every service in its `needs` becomes available. |
| **Deactivation** | When a service stops being available, the kernel unmounts all active consumers (dependents first) and returns them to `pending`. Their tasks stop first within the grace period. |
| **`await group.add(id, plugin)`** | Adds a plugin to a running group, mounting it if its needs are met and cascading activation to any pending plugins waiting on its services. Validates `Unmet`, `Clash`, and `Cycle` before mutating state. |
| **Runtime failure** | If `mount` raises after startup, the plugin becomes `failed`; the kernel reverts its partial effects, logs the error, and keeps running. The plugin stays failed until replaced. |
| **`await group.remove(id)`** | Deactivates dependents, unmounts the plugin, and removes it from the group. |
| **`await group.replace(id, plugin)`** | Removes and re-adds under the same ID so dependents remount against the new services. Replacing a plugin with itself restarts it and clears failure state. |

### What stays unchanged

- **Existing deployments behave identically.** At startup, the kernel walks plugins in listed order, skipping ahead to those whose needs are met — producing the same dependency order defined by KERNEL-1 when all needs are satisfiable.
- **Three-phase startup.** Mount all mountable plugins, run `ctx.ready` callbacks, then start tasks.
- **Late activation.** Plugins activating after startup run `ctx.ready` callbacks and start tasks immediately, matching dynamically mounted groups today (KERNEL-19).
- **Groups.** Groups remain mounted and torn down with their owning plugin, and their child plugins inherit the reactive lifecycle.
- **Class declarations.** `needs`, `provides`, and `ctx.provide` stay unchanged; failing to provide a declared service still raises `NotProvided`.

### Rule updates

| Rule | Change |
|---|---|
| KERNEL-2 | `Unmet` applies only to needs covered by choice 1. `Clash` and `Cycle` remain pre-mount errors. |
| KERNEL-5 | Applies to startup; runtime `mount` failures follow choice 2. |
| KERNEL-6 | `run` must not exit when the kernel itself cancels a task during deactivation. |
| New rules | One rule and matching test per row of the lifecycle model above. |
| Limitations | Remove "Plugins inside a running group cannot be added or removed" and the README's "does not hot-swap individual plugins". |

### Deferred to later iterations

None of these are required for plugins to wait on services:

- Reconciling changed deployment YAML files against a running kernel (built atop `add`, `remove`, and `replace`).
- Hot module replacement when source files change.
- Providers dynamically providing or withdrawing services after `mount` completes.
- In-place configuration updates without restarting the plugin.
- Service access waterfalls, `ctx.intercept`, and kernel lifecycle events (already listed as unbuilt in the reference).

## Open design decisions

| # | Decision | Recommendation | Alternative | Cost of alternative |
|---|---|---|---|---|
| 1 | Unmet dependencies at startup | Raise `Unmet` if no plugin in the group or ancestors *declares* the service; wait if a plugin declares it but is not yet active. | Always wait (Cordis). | A misspelled or omitted dependency silently stalls a plugin with only a log line. |
| 2 | Failing `mount` | Abort startup and raise as today; at runtime, mark `failed`, log, and keep running. | Mark `failed` and continue at startup too (Cordis). | Deployments can come up half-broken. |
| 3 | Observing plugin state | `group.states()` plus one log line per transition. | Also emit typed kernel events per transition. | Introduces kernel-emitted events before anything in scope needs them. |
| 4 | Optional dependencies | No; plugins that can operate without a service omit it from `needs`. | Add optional needs. | Second declaration mechanism and nullable `ctx.get`. |
| 5 | Tracking deferred work | File GitHub issues on `richardhundt/firebox`, one per deferred item. | Keep only in this document. | Deferred items have no independent tracking. |

## Definition of done

- [ ] Every row of the lifecycle model has a rule in firebox's reference and a matching test.
- [ ] Existing deployments start in the same order and existing tests pass apart from the rule changes above.
- [ ] A test adds a provider to a running group and verifies a pending plugin mounts, runs `ctx.ready`, and starts its task.
- [ ] A test removes a provider and verifies dependents stop tasks and unmount first, return to `pending`, and remount when a provider returns.
- [ ] A test verifies `run` continues running when the kernel deactivates a plugin that owns a task.
- [ ] `plan` lists plugins that would start waiting and the services they await.
- [ ] The reference's "Compared with Cordis", "Design choices", and "Limitations" sections reflect the new behaviour.
- [ ] Tinderbox and Kindling pass against the updated firebox.
