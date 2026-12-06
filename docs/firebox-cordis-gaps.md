# Firebox and Cordis: gap analysis and closure plan

**Status, 2026-12-05:** gap analysis against Cordis written prior to implementation, with open design decisions listed in Section 6. (See the status update at the end of Section 4 for how each gap was later closed.)

**Guiding rule:** firebox should not depart from Cordis unless there is a substantive technical reason beyond legacy compatibility. As a general-purpose open-source kernel, lifecycle consistency with Cordis is the baseline.

**Sources.** The Cordis paper (arXiv 2608.25512, version 1), re-read for this analysis: sections 3.2.3, 3.4.2, 4.4, 5.1 to 5.3, and 6.1 to 6.5; Koishi's documentation for its `ready` event; and firebox 0.3.0 as released. Every statement about Cordis rests on the paper rather than Cordis's source code unless noted otherwise. The paper describes Cordis v4, whereas Koishi runs on Cordis v3 (section 5.3, footnote 4).

This document concerns firebox (`~/Code/firebox`). It lives here alongside [firebox-reactive-lifecycle.md](firebox-reactive-lifecycle.md) because firebox does not yet have a directory for design proposals.

## Summary

- **Python satisfies every requirement of section 6.4.** No object proxy is needed. Section 1 explains why and corrects an earlier misconception about proxies.
- **Firebox's lifecycle rules match Cordis, but its execution strategy differs.** Firebox applies one change at a time under a kernel-wide lock, whereas Cordis runs each component as its own state machine. This is the largest gap (G1). *Correction, 2026-12-05:* applying one change at a time is a valid scheduling policy in the calculus (section 4.2.2), so the gap is with the concurrent implementation in section 5.1.3 rather than with the reachable states. [firebox-fiber-lifecycle.md](firebox-fiber-lifecycle.md) explains what closing G1 buys.
- **Six additional gaps exist in the kernel and loader (G2 to G7).** Five stem from habits carried over from the static kernel or from a mistaken assumption. One has a substantive trade-off on both sides (G3, isolation).
- **The current issue with `ready` is not a kernel gap.** Section 3.4.2 places a commutativity obligation on every service provider, and three of Tinderbox's services do not meet it. Section 4 lists them.

## 1. Section 6.4 against Python

Section 6.4 lists what a host language must provide. Python provides every item.

| Requirement of section 6.4 | In Python | In firebox 0.3.0 |
|---|---|---|
| Closures, so an inverse can capture the state it restores | Closures and context managers | `ctx.defer`, `ctx.enter`; the kernel runs them in reverse order on unmount |
| Runtime introduction and retraction of component code: "a programmatic module registry" | `sys.modules` and `importlib`: modules can be evicted and re-imported | Not used; firebox lacks hot module replacement (G6) |
| Well-typed dependency access at the type level | Services are keyed by class, so `ctx.get(Store)` has type `Store` | Done. TypeScript requires module augmentation for this; Python does not. |
| Mediated runtime access to dependencies: "a way to interpose on access transparently […] e.g., via JavaScript's Proxy object or Python's descriptor protocol (`__get__`)" | Calling a method on the context is already mediated; descriptors would add attribute syntax (`self.store`) | `ctx.get(Service)` mediates access |
| Asynchronous transitions | The paper cites Python coroutines: the host must spawn a task per transition (section 5.1.3, footnote 2) | `asyncio` tasks |

**Cordis mediates reading a key from the context, not accesses on the service object itself.** Algorithm 6 (section 5.1.4) resolves `ctx[key]` against the reading component's committed view and rejects undeclared keys. Firebox's `ctx.get` does both: it returns the service instance the plugin was mounted against (KERNEL-27) and raises `NotDeclared` for undeclared keys.

**Cordis does not swap bindings underneath a loaded component.** "A fiber reads the same bindings for as long as it is loaded, its own teardown included" (section 5.1.3). A component reloads whenever the provider of one of its keys changes. Firebox behaves identically.

**Correction.** Firebox's reference previously stated that Cordis "intercepts each read" of a service and that firebox could not do so without a proxy. Both points were mistaken. Bindings stay fixed while a component is loaded in both Cordis and firebox. What Cordis re-evaluates on each access is interception metadata (G4), and Python needs no proxy for that either.

## 2. What already matches

Each behaviour below is already implemented in firebox 0.3.0 as specified in the paper.

| Cordis | Section |
|---|---|
| Components declare what they need and what they provide; one component provides a given key | 4.1 |
| Every effect registered through a component's context is reverted on unload, in LIFO order | 3.1, 5.1.1 |
| A component activates when all declared keys are provided and deactivates when any key disappears | 3.2 |
| Bindings are identified by provider identity rather than value, so replacing a provider reloads its dependents | 5.1.3 |
| A departing provider stops providing first and unloads only after its dependents finish unloading | 5.1.3, Theorem 70 |
| A component that fails during loading is marked failed, its siblings keep running, and it is not retried until revised | 4.4 |
| A provider can withdraw a binding and install a fresh one | 5.1.2 |
| Revising a component's configuration retires and re-inserts it unless the component accepts the new configuration in place | 4.4, 5.2.1 |
| Accessing an undeclared key raises an error | 5.1.4, 6.3 |
| A `ready` listener registered after startup is invoked immediately | Koishi documentation |

The final row describes firebox 0.3.0. A 2026-12-05 patch that departed from this behaviour was withdrawn (G7).

## 3. The gaps

### G1. The lifecycle serializes all transitions

| | |
|---|---|
| **Cordis** | Each component is a fiber with its own state (`INACTIVE`, `LOADING`, `ACTIVE`, `UNLOADING`, `FAILED`) and its own transition task. `refresh` recomputes a fiber's target view whenever a binding changes. An in-flight transition finishes before the fiber re-checks its target. Fibers transition concurrently, and a provider's unload waits for its dependents (Algorithm 5; Theorems 70 and 73). |
| **Firebox** | Every lifecycle mutation acquires a kernel-wide lock. A single loop unmounts and mounts plugins one at a time until no work remains. |
| **Cost today** | A slow `mount` blocks every other lifecycle change, including supervisor restarts. Startup mounts plugins sequentially. A `mount` that awaits another task which mutates plugins deadlocks (documented as a limitation in the reference). |
| **Why firebox differs** | A global lock was simpler to implement initially, which is not a sufficient reason to depart from Cordis. |
| **How to close** | Port Algorithm 5: give each plugin a target view, a committed view, and a transition task; trigger `refresh` on each provision change; remove the kernel lock. Rules KERNEL-22 through KERNEL-28 remain intact. |
| **Size** | Large: the lifecycle half of `kernel.py` (about 400 lines) plus tests. |

### G2. Startup rejects states that Cordis lets wait

| | Cordis | Firebox |
|---|---|---|
| A component needing a key no entry provides | It "stays inactive until it appears, without erroring" (section 5.3). Entries are instantiated together without load ordering (Theorem 70). | Startup raises `Unmet`. |
| A component raising during load | It becomes `FAILED`, and "the failure likewise stays on the fiber rather than propagating to its parent, leaving siblings running" (section 4.4). | Startup aborts. |
| A component declaring a key without installing it | Allowed; its dependents wait (section 5.2.1, note on Definition 76). | Raises `NotProvided`, unless the plugin called `ctx.later`. |
| A dependency cycle | Affected components stay inactive, and "a runtime can report it" (section 6.5). | Raises `Cycle`. |

- **Why firebox differs:** all four are fail-loud habits inherited from a static deployment model. In a dynamic system, "not provided yet" and "never provided" are indistinguishable at startup, which is why Cordis does not raise.
- **Cost today:** a deployment cannot start if a plugin waits for a provider that another plugin will add later — the exact control-plane use case the reactive lifecycle was built for.
- **How to close:** align the kernel with Cordis in all four rows. Move diagnostics to operator-facing output: `plan` and startup logs report every waiting plugin and every unsatisfied dependency. Make strict validation a CLI option (such as `run --strict`) rather than a kernel rule. `ctx.later` then becomes unnecessary.
- **Size:** small to medium.

### G3. Groups always isolate

| | |
|---|---|
| **Cordis** | Single tree. Every binding is visible across the entire tree unless a context isolates that key. Isolation is per key. An entry's `isolate` field accepts `true` (a private realm) or a string (a named realm shared by all entries using that string; sections 3.2.3 and 5.2.1). A group is purely a list of entries. |
| **Firebox** | A group always hides every service its plugins provide. Services flow downward only, never upward or sideways. Events follow the same scoping rule. |
| **Cost today** | A group cannot be used solely to organize entries or include a file, because its services are hidden from the rest of the deployment. Two groups cannot share a service hidden from a third without hoisting the provider above all of them. |
| **Why firebox differs** | Multi-tenancy: a tenant's group should not accidentally leak services, and an isolated default cannot be forgotten. This is a substantive argument about the default, not about the isolation mechanism. |
| **How to close** | Add Cordis's `isolate` field on entries and realm tables in the kernel. The default (shared as in Cordis vs. isolated as today) is then a separate policy decision. |
| **Size:** | Medium to large; changing the default affects existing deployment files. |

### G4. Interception metadata is read at mount time, not at access time

| | |
|---|---|
| **Cordis** | A provider is a function from metadata to a value. Accessing a binding evaluates the provider with context-carried metadata merged over the consumer's declared metadata (Definitions 26 and 27). Metadata "is consulted only when a binding is accessed", so the loader updates it "in place", and it "can be installed, reconfigured, or removed at runtime without triggering any reload" (sections 5.1.2, 5.2.1, and 6.3). |
| **Firebox** | `ctx.intercept` settings are passed to a factory once, when the consumer mounts. Updating them requires a remount. Consumers cannot declare metadata, and entries have no `intercept` field. |
| **Why firebox differs** | Built under the mistaken assumption that per-access reads required a proxy. In practice, the object returned by a factory can read its consumer's live settings on each call. |
| **How to close** | Make `Consumer.settings` compute the merged metadata live on each read. Add an `intercept` field to deployment entries and update it in place during `apply`. Allow plugins to declare per-dependency metadata. |
| **Size** | Small to medium. |

### G5. The loader

| Cordis's loader (section 5.2.1) | Firebox |
|---|---|
| Entries have `id`, `url`, `isolate`, `intercept`, `config`, `disabled` | `id`, `name`, `config`, `disabled` (G3, G4) |
| A group reconciles a changed entry list as a recursive keyed diff over its children | `apply` replaces the entire group ([issue 10](https://github.com/richardhundt/firebox/issues/10)) |
| A component revising its own configuration or disabling itself writes the change back to its entry | Not built |
| Modules load concurrently | Loaded sequentially (G1) |

Write-back is the one item where a genuine ambiguity exists: a firebox deployment consists of a hand-written root file overlaid by patches, so the target file for written-back changes requires an explicit design choice.

### G6. Hot module replacement

- **Cordis:** implemented as a component, `@cordisjs/hmr`. It identifies changed files, marks importing modules as accepted, reloads entries whose import trees reach an accepted module, and restores the previous module cache if an import fails (section 5.2.2, Algorithms 8 to 10).
- **Firebox:** not built; the reference marks it "not planned".
- **Why firebox differs:** Initially omitted under the concern that reloading a Python module creates new class objects and breaks firebox's class-keyed services. That objection does not hold: Algorithm 8 reloads every module that imports a changed module, so all importers receive the new class together, just as JavaScript importers receive the new module.
- **How to close:** build an `hmr` plugin. Python exposes its module registry via `sys.modules`, and the import graph can be extracted from module source or globals.
- **Size:** medium. This is a development feature that lets a running process pick up code changes without restarting.

### G7. `ready`, and what `Kernel.run` waits for

- **`ready` itself matches Koishi in 0.3.0.** During startup, the kernel invokes `ready` callbacks once all plugins are mounted; afterwards, newly registered callbacks run immediately.
- **The reference teaches the wrong pattern.** It advises using `ctx.ready` "for work that depends on what other plugins registered". That is the exact non-commutative pattern section 3.4.2 forbids (see Section 4 below). Both that guidance and the design choice "a task starts only after every plugin is mounted" are leftovers from the static kernel.
- **`Kernel.run` exits when a task exits.** Cordis has no task concept: long-running work is an effect with an inverse. "Run until a task ends" is also a static-kernel rule that already requires special cases for dynamically added plugins.
- **How to close:** rewrite the `ready` guidance and document the provider commutativity obligation in the reference. Define what ends `Kernel.run`: end only on an explicit stop request, an OS signal, or `fail`.
- **Size:** small.

## 4. Outside the kernel: the provider's obligation

Section 3.4.2 requires service operations to commute, placing the proof obligation on "the component providing the key and on no component consuming it". Its example of a compliant service: "a table of entries is commutative when each registration takes an entry of its own, registration of a route or of an event listener being the representative case […] either registration can be withdrawn while the other stands." Its counter-example: "an ordered chain is not commutative, since a middleware inserted before another sees a different request."

The loader relies on this property. Theorem 80 guarantees that the settled system state is "a function of the final configuration alone", independent of change order.

A service that snapshots registrations once at `ready` does not commute: registering before `ready` takes effect, whereas registering afterwards does not. Three Tinderbox services behave this way, and a fourth matches the paper's counter-example:

| Tinderbox service | Previous behaviour | What the paper requires |
|---|---|---|
| Runtime | Fixed its actors to "the ones that it began with"; later registration raised `AlreadyRunningError` | Accept registration at any time and withdraw it on unload. Section 6.2 calls this a service broker: each provider "registers with the broker through a revertible effect". **Done on 2026-12-05** ([runtime.md](runtime.md), RUNTIME-6 and ROLE-13). |
| Agent | Built once in `ready` with the tools registered up to that point | Read offered tools at each turn. **Done on 2026-12-05** (ROLE-6). |
| App routes | Built once when the web server task started | **Done on 2026-12-05:** the web server serves the current app state on each request (PLUGIN-5). |
| App middleware | "The first that is put is the outermost" | An ordered chain — the paper's own non-commutative counter-example. Needs an explicit ordering independent of mount order. |

Kindling's friction notes 019, 020, and 022 stem directly from the first row. With the runtime acting as a broker, a failing actor fails only its own plugin and recovers without taking down or unmounting the runtime or anything else.

**How an actor fault reaches its plugin.** The paper does not model provider errors at request time; its failure model covers load-time errors only (section 4.4). Because this sits at the host boundary, the design belongs to firebox and Tinderbox. The runtime invokes a `fault` callback registered with the actor, and the actor's plugin ends a task of its own with that exception — which is how firebox 0.3.0 marks a plugin failed.

**Status of all gaps, 2026-12-05.** G1 and G2 shipped in firebox 0.4.0 ([firebox-fiber-lifecycle.md](firebox-fiber-lifecycle.md)). G4 and G5 shipped in firebox 0.5.0 ([firebox-interception-and-loader.md](firebox-interception-and-loader.md)), writing back to the patch file beside the root file. G3 was built in firebox commit `9f07f92` ([firebox-isolation.md](firebox-isolation.md), including its "As built" notes): services are shared across the kernel unless an entry's `isolate` field assigns a realm, with `isolate: true` on a group preserving the previous group-scoping behaviour as an option. G7's `ready` guidance was updated in the reference. G6 was built in firebox commit `df5327d` ([firebox-module-replacement.md](firebox-module-replacement.md), with "As built" notes): the `hmr` plugin and its `Reloader` engine. G7's run-lifetime rule was built in firebox commit `008375e` ([firebox-run-lifetime.md](firebox-run-lifetime.md)): a run ends on `finish`, `fail`, a signal, cancellation, or an unhandled failure under `strict`. That closed every gap in this analysis. G3, G6, and G7 shipped in firebox 0.6.0, which Tinderbox now requires.

## 5. Proposed implementation order

1. **Tinderbox's services (Section 4).** Requires no kernel changes and resolves Kindling's open friction notes.
2. **G7's guidance,** alongside step 1, to document the provider obligation.
3. **G1 with G2.** Because the fiber state machine has no single moment at which startup could reject a deployment, the two belong together.
4. **G4 and G5,** built on the new lifecycle. Issue 10 is part of G5.
5. **G3,** once the isolation default is settled.
6. **G6.**

## 6. Open design decisions

| Decision | Recommendation |
|---|---|
| G3: Should bindings be shared across the tree by default (Cordis) or isolated per group (current firebox)? | Implement Cordis's mechanism (`isolate` per key, realms). For the default, tenancy is the only counter-argument, so follow Cordis and have tenant entries specify `isolate`. |
| G2: Should `run` offer a `--strict` flag that turns waiting plugins into a startup error? | Yes, as a CLI option; the kernel itself stays permissive. |
| G5: Should firebox write a component's self-revisions back to the deployment file? | Defer until the target file is defined; document as an intentional departure until then. |
| G7: What should `Kernel.run` wait for? | An explicit stop request, an OS signal, or `fail`. |
| Implementation order (Section 5) | As listed. |
