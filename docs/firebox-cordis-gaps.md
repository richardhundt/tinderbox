# Firebox and Cordis: the gaps, and how to close each

**Status, 2026-12-05:** an analysis by Claude, on Richard's word: "analyze the gaps to Cordis, and see how to close them." Nothing in it is built or decided. The decisions that are Richard's are in the last section.

Richard's rule for firebox, the same day: "can we please not depart from Cordis unless we have a better reason than 'it was different before'. […] Now that it is designed to be shipped as a general open source project, it needs to be viewed as something generally useable. The life-cycle really matters."

**Sources.** The Cordis paper (arXiv 2608.25512, version 1), read again for this analysis: sections 3.2.3, 3.4.2, 4.4, 5.1 to 5.3 and 6.1 to 6.5. Koishi's documentation of its `ready` event. Firebox 0.3.0 as released. I did not read Cordis's source again, so each statement about Cordis rests on the paper unless it says otherwise. The paper describes Cordis v4, and Koishi runs on Cordis v3 (section 5.3, footnote 4).

This document is about firebox (`~/Code/firebox`). It is kept here, beside [the scope of the lifecycle](firebox-reactive-lifecycle.md), because firebox has no place for proposals yet.

## Summary

- **Python meets every requirement of section 6.4.** No object proxy is needed. Section 1 says why, and corrects what I said about proxies.
- **The rules of firebox's lifecycle match Cordis. The way firebox executes them differs.** Firebox makes one change at a time under a lock, and Cordis runs each component as its own state machine. This is the largest gap (G1). Correction, the same day: one change at a time is a scheduling policy that the calculus allows (section 4.2.2), so the gap is to the implementation of section 5.1.3 and not to where a system settles. [The shape of G1 and G2](firebox-fiber-lifecycle.md) says what that buys.
- **Six more gaps are in the kernel and the loader** (G2 to G7). For five of them my reason for departing was a habit of the static kernel or a wrong belief. One has an argument on both sides (G3, isolation).
- **Today's problem with `ready` is not a gap in the kernel.** The paper puts an obligation on each provider of a service (section 3.4.2), and three of Tinderbox's services do not meet it. Section 4 lists them.

## 1. Section 6.4 against Python

Section 6.4 names what a host language must supply. Python supplies each item.

| Requirement of section 6.4 | In Python | In firebox 0.3.0 |
|---|---|---|
| Closures, so that an inverse is a value that captures the state it restores | Closures and context managers | `ctx.defer`, `ctx.enter`; the kernel runs them in reverse order at unmount |
| A component's code can be introduced and retracted at runtime: "a programmatic module registry" | `sys.modules` and `importlib`: a module can be evicted and imported again | Not used. Firebox has no hot module replacement (G6). |
| At the type level, access to a dependency is well typed | A service is identified by its class, so `ctx.get(Store)` has the type `Store` | Done. TypeScript needs module augmentation for this; Python does not. |
| At runtime, access to a dependency is mediated: "a way to interpose on access transparently […] e.g., via JavaScript's Proxy object or Python's descriptor protocol (`__get__`)" | A method call on the context is mediated already. The descriptor protocol would add property syntax (`self.store`). | `ctx.get(Service)` is the mediated access. |
| Asynchronous transitions | The paper names Python coroutines: the host must spawn a task for a transition (section 5.1.3, footnote 2) | `asyncio` tasks |

**What Cordis mediates is the read of a key from the context, not the service object.** Algorithm 6 (section 5.1.4) resolves `ctx[key]` against the committed view of the component that reads, and it rejects a key that the component did not declare. Firebox's `ctx.get` does both: it returns the service that the plugin was mounted against (KERNEL-27), and it raises `NotDeclared`.

**Cordis does not change the binding under a loaded component.** "A fiber reads the same bindings for as long as it is loaded, its own teardown included" (section 5.1.3). A component is loaded again when the provider of one of its keys changes. Firebox does the same.

**Correction.** I wrote in firebox's reference that Cordis "intercepts each read" of a service and that firebox cannot, for lack of a proxy. That was wrong twice. The binding is fixed while a component is loaded, in Cordis as in firebox. What Cordis reads at each use is the interception metadata (G4), and Python needs no proxy for that either.

## 2. What matches

Each of these is in firebox 0.3.0 as the paper has it.

| Cordis | Section |
|---|---|
| A component declares what it needs and what it provides, and one component provides a key | 4.1 |
| Every change that a component makes through its context is undone when it unloads, last one first | 3.1, 5.1.1 |
| A component is activated when its declared keys are provided, and deactivated when one of them is not | 3.2 |
| A binding is identified by its provider, not by its value, so a replaced provider reloads its dependents | 5.1.3 |
| A provider that leaves stops providing first, and it is unloaded after its dependents | 5.1.3, Theorem 70 |
| A component that fails is marked as failed, its siblings run on, and it is not tried again until it is revised | 4.4 |
| A provider withdraws a binding and installs it afresh | 5.1.2 |
| A revision of a component's configuration retires it and inserts it again, unless the component takes the new payload in place | 4.4, 5.2.1 |
| Access to an undeclared key is an error | 5.1.4, 6.3 |
| A `ready` listener that is registered after the application has started is called at once | Koishi's documentation |

The last row is firebox 0.3.0. The change that I built on 2026-12-05 departed from it and is withdrawn (G7).

## 3. The gaps

### G1. The lifecycle runs one change at a time

| | |
|---|---|
| **Cordis** | Each component is a fiber with its own state (`INACTIVE`, `LOADING`, `ACTIVE`, `UNLOADING`, `FAILED`) and its own transition task. `refresh` recomputes a fiber's target on every change of a binding. A transition that has begun runs to its end, and then the fiber compares its target again. Fibers transition concurrently, and a provider's unload waits for its dependents (Algorithm 5; Theorems 70 and 73). |
| **Firebox** | One change holds a lock on the whole kernel. A loop unmounts and mounts one plugin after another until nothing is left to do. |
| **What it costs today** | A slow `mount` blocks every other change, a supervisor's restart included. A start mounts plugins one after another. A `mount` that waits for another task which changes the plugins deadlocks: the reference lists this as a limitation. |
| **Why firebox differs** | I chose the lock because it was simpler to build. That is not a reason under the rule. |
| **How to close** | Port Algorithm 5: a target, a committed view and a transition task for each plugin; `refresh` on each provision; no kernel lock. The rules KERNEL-22 to KERNEL-28 keep their statements. |
| **Size** | Large: the lifecycle half of `kernel.py`, about 400 lines, and its tests. |

### G2. A start refuses what Cordis lets wait

| | Cordis | Firebox |
|---|---|---|
| A component whose key nobody provides | It "stays inactive until it appears, without erroring" (section 5.3). Entries are instantiated together, with no load order (Theorem 70). | A start raises `Unmet`. |
| A component that raises while it loads | It is `FAILED`, and "the failure likewise stays on the fiber rather than propagating to its parent, leaving siblings running" (section 4.4). | At a start, the start stops. |
| A component that declares a key and does not install it | Allowed: its dependents wait (section 5.2.1, the note on Definition 76). | `NotProvided`, unless the plugin called `ctx.later`. |
| A dependency cycle | The components stay inactive, and "a runtime can report it" (section 6.5). | `Cycle` is raised. |

- **Why firebox differs:** each is a fail-loud habit from a deployment that never changed. In a system that changes, "not yet" and "never" look the same, which is why Cordis does not raise.
- **What it costs today:** a deployment cannot start with a plugin that waits for a provider which another plugin adds later. That is the control-plane case that the lifecycle was built for.
- **How to close:** the kernel follows Cordis in all four rows. The reports move to where an operator reads them: `plan` and the start's log name each plugin that waits and each need that no entry declares. Strictness becomes an option of the command, for example `run --strict`, and is no longer a rule of the kernel. `ctx.later` is then not needed.
- **Size:** small to medium.

### G3. A group always isolates

| | |
|---|---|
| **Cordis** | One tree. A binding is visible in the whole tree unless a context isolates that key. Isolation is per key. An entry's `isolate` field takes `true` for a realm of its own, or a string for a realm that every entry naming the string shares (sections 3.2.3 and 5.2.1). A group is only a list of entries. |
| **Firebox** | A group hides everything that its plugins provide, always. A service flows down and never up or sideways. Events are scoped the same way. |
| **What it costs today** | A group cannot be used only to organise entries or to include a file: its services disappear from the rest. Two groups cannot share a service that a third does not see, except by moving the provider above all of them. |
| **Why firebox differs** | Tenancy: a tenant's group should not leak, and a default that isolates cannot be forgotten. This is a reason of substance, and it argues about the default, not about the mechanism. |
| **How to close** | An `isolate` field on an entry with Cordis's meaning, and realms in the kernel. Then the default is a separate decision: shared as in Cordis, or isolated as today. |
| **Size** | Medium to large, and it changes existing deployment files if the default changes. |

### G4. Interception is read at mount, not at use

| | |
|---|---|
| **Cordis** | A provider is a function from metadata to a value. A read evaluates it with the metadata that the context carries, merged with the metadata that the reading component declares (Definitions 26 and 27). The metadata "is consulted only when a binding is accessed", so the loader updates it "in place", and it "can be installed, reconfigured, or removed at runtime without triggering any reload" (sections 5.1.2, 5.2.1 and 6.3). |
| **Firebox** | `ctx.intercept` settings are handed to a factory once, when the consumer is mounted. A change needs a remount. A consumer cannot declare metadata. An entry has no `intercept` field. |
| **Why firebox differs** | I believed that reading at each use needed a proxy. It does not: the object that a factory made can read its consumer's settings each time it is called. |
| **How to close** | `Consumer.settings` becomes a live read of the merged metadata. An entry gets an `intercept` field, and `apply` updates it in place. A plugin can declare metadata beside a need. |
| **Size** | Small to medium. |

### G5. The loader

| Cordis's loader (section 5.2.1) | Firebox |
|---|---|
| An entry has `id`, `url`, `isolate`, `intercept`, `config`, `disabled` | `id`, `name`, `config`, `disabled` (G3, G4) |
| A group applies a changed list of entries as a diff over its children, recursively | `apply` replaces the whole group ([issue 10](https://github.com/richardhundt/firebox/issues/10)) |
| A component that revises its own configuration, or disables itself, has the change written back to its entry | Not built |
| Modules are loaded concurrently | One after another (G1) |

Write-back is the one row where I still see a reason: a firebox deployment is a hand-written file with patches over it, and which file would receive the change is not defined. It is Richard's to decide.

### G6. Hot module replacement

- **Cordis:** a component, `@cordisjs/hmr`. It finds the modules that changed, accepts every module that imports one of them, reloads the entries whose import tree reaches an accepted module, and restores the old modules when an import fails (section 5.2.2, Algorithms 8 to 10).
- **Firebox:** not built, and the reference says "not planned".
- **Why firebox differs:** I argued that a reloaded Python module yields new classes, and a service is identified by its class. The argument does not hold. Algorithm 8 reloads every module that imports a changed module, so every importer gets the new class, as every JavaScript importer gets the new module.
- **How to close:** an `hmr` plugin. Python has the module registry (`sys.modules`); the import graph can be read from each module's source or from its globals.
- **Size:** medium. It is a development feature, and it is what lets a running system take a changed plugin without a restart.

### G7. `ready`, and what a run waits for

- **`ready` itself matches Koishi in 0.3.0.** At a start the kernel calls the callbacks when every plugin is mounted, and afterwards at once.
- **The reference teaches the wrong use.** It says to use `ctx.ready` "for work that depends on what other plugins registered". That is the pattern which section 3.4.2 rules out (section 4 below). The sentence, and the design choice "a task starts only after every plugin is mounted", are from the static kernel.
- **`Kernel.run` ends when a task ends.** Cordis has no tasks: long-running work is an effect with an inverse. "Run until a task ends" is a rule of the static kernel too, and it already needs an exception for a plugin that is added later.
- **How to close:** rewrite the guidance on `ready`, and state the provider's obligation in the reference. Decide what `run` waits for: my proposal is a stop request, a signal, or `fail`, and nothing else.
- **Size:** small.

## 4. What is not the kernel's: the obligation on a provider

Section 3.4.2 requires that the operations which a service offers commute, and it puts the proof on "the component providing the key and on no component consuming it". Its example of a service that meets this: "a table of entries is commutative when each registration takes an entry of its own, registration of a route or of an event listener being the representative case […] either registration can be withdrawn while the other stands." Its example of one that does not: "an ordered chain is not commutative, since a middleware inserted before another sees a different request."

The loader depends on this. Theorem 80 makes the state that a system settles in "a function of the final configuration alone", whatever the order of the changes.

A service that reads once, at `ready`, what was registered with it does not commute: a registration before that moment counts, and the same registration after it does not. Three of Tinderbox's services are of that kind, and a fourth is the paper's own counter-example:

| Tinderbox's service | What it does today | What the paper asks |
|---|---|---|
| The runtime | Its fillers were "the ones that it began with"; a later registration raised `Running` | A registration at any time, withdrawn when its plugin unloads. Section 6.2 calls this a service broker: each provider "registers with the broker through a revertible effect". **Done on 2026-12-05** ([runtime.md](runtime.md), RUNTIME-6 and ROLE-13). |
| An agent | Was built once, in `ready`, with the tools offered by then | The tools offered at each turn. **Done on 2026-12-05** (ROLE-6). |
| The app's routes | Built once, by the web server's task | Done on 2026-12-05: the web server serves the app as it is at each request (PLUGIN-5) |
| The app's middleware | "The first that is put is the outermost" | An ordered chain, which the paper names as not commutative. It needs an order that does not depend on the order of mounting. |

Kindling's friction notes 019, 020 and 022 follow from the first row. With the runtime as a broker, a broken filler fails its own plugin and comes back without the runtime, and nothing else is unmounted.

**How a filler's fault reaches its plugin.** The paper says nothing about an error of a provider at the time of a request: its failures are those of a component that loads (section 4.4). This is at the boundary, so the design is firebox's and Tinderbox's own. The runtime calls a `fault` function that was given with the filler, and the filler's plugin ends a task of its own with that error, which is how firebox 0.3.0 marks a plugin as failed.

**Status of the gaps, 2026-12-05.** G1 and G2 are in firebox 0.4.0 ([the shape](firebox-fiber-lifecycle.md)). G4 and G5 are in firebox 0.5.0 ([the shape](firebox-interception-and-loader.md)), with write-back into the patch beside the root file; G3 is built in firebox, commit `9f07f92` ([the shape](firebox-isolation.md), with what differs as built): a service is shared by the whole kernel unless an entry's `isolate` gives it a realm, and `isolate: true` on a group is the earlier behaviour as an option. It is not released. G7's guidance on `ready` is in the reference; what `run` waits for is not changed. G6 is built in firebox, commit `df5327d` ([the shape](firebox-module-replacement.md), with what differs as built): the `hmr` plugin and its engine, `Reloader`. G3 and G6 are not released; they go out together. G7's question of what `run` waits for is built in firebox, commit `008375e` ([the shape](firebox-run-lifetime.md)): a run ends on `finish`, `fail`, a signal, a cancellation, or an unanswered failure under `strict`. With it every gap of this analysis is closed in code; G3, G6 and G7 are not released.

## 5. A proposed order

1. **Tinderbox's services (section 4).** No change to the kernel. It answers Kindling's open notes.
2. **G7's guidance,** with the first step, because it says why.
3. **G1 with G2.** The fiber machine has no moment at which a start could refuse, so the two belong together.
4. **G4 and G5,** on the new lifecycle. Issue 10 is part of G5.
5. **G3,** after its decision.
6. **G6.**

## 6. The decisions that are Richard's

| Decision | My recommendation |
|---|---|
| G3: is a binding shared in the whole tree by default, as in Cordis, or isolated by a group, as today? | Build Cordis's mechanism (`isolate` per key, realms). On the default I have no better reason than tenancy's, so I would follow Cordis and have a tenant's entry say `isolate`. |
| G2: may `run` have a strict option that turns a waiting plugin into an error? | Yes, as an option of the command. The kernel does not refuse. |
| G5: does firebox write a component's own revision back to the deployment file? | Not until it is clear which file receives it. This would stay a stated departure. |
| G7: what does `Kernel.run` wait for? | A stop request, a signal, or `fail`. |
| The order of section 5 | As listed. |
