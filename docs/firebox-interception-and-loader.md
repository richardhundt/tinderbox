# Design note: live interception metadata and loader reconciliation (G4 with G5)

**Status, 2026-12-05:** designed and implemented for G4 and G5, and released in firebox 0.5.0 (commit `bcfc487`, on PyPI), closing issue 10. Tinderbox's and Kindling's test suites pass unchanged. Firebox added rules KERNEL-44, KERNEL-45, CONFIG-11, and CONFIG-12, and updated KERNEL-31 and KERNEL-38.

The final implementation differs from the design below in four places:

- **`Plugin.reconfigure` can return an `Applied` result.** A plugin that mounts a group reports nested changes via `Applied`, and the kernel merges them into its own result under the group's ID. The original design had `GroupOf.reconfigure` return a plain `bool`.
- **`Applied` is defined in `firebox.plugin`,** because `Plugin.reconfigure` references it. `from firebox import Applied` is unchanged.
- **`PluginRevised` carries the plugin's full path** (e.g., `acme/store`), and write-back places nested plugin revisions under the parent group's `config.entries` in the patch file.
- **Patches merge group entries by ID.** Previously, an `entries` list in a patch replaced the group's entire entry list, so writing back a single plugin inside a group would have dropped its siblings.

---

*The design note as originally presented before implementation:*

Follows [firebox-cordis-gaps.md](firebox-cordis-gaps.md), G4 and G5. The Cordis paper is the authority: arXiv 2608.25512, sections 3.2.3, 5.1.2, 5.2.1, and 6.3, re-read for this design. Host-level choices outside the paper are marked as firebox's own.

## What the paper specifies

**Interception (Definitions 26 and 27).** A provider is a function from metadata to a value. Accessing a binding evaluates:

    value = provider(declared ⊕ carried)

- *Declared* metadata comes from the consuming component: its specification attaches metadata to each key it needs.
- *Carried* metadata comes from the context: `ctx.intercept(key, metadata)` derives a child context that merges the new metadata over inherited metadata, with the new metadata taking precedence.
- Merging is right-biased, "so [the carried metadata] takes priority and can override the component's declaration, letting an enclosing context constrain how a component uses a coeffect without modifying that component".
- Metadata "is consulted only when a binding is accessed". The loader therefore updates an entry's `intercept` "in place", and it "can be installed, reconfigured, or removed at runtime without triggering any reload".

**The loader (section 5.2.1).** Each entry records `id`, `url`, `isolate`, `intercept`, `config`, and `disabled`. The binding between an entry and its fiber "runs in both directions":

| Change | Loader action |
|---|---|
| `id`, `url` | Rebuilds the entry |
| `isolate` | Reassigns the entry's realms |
| `intercept` | Updates metadata in place without reloading |
| `config` | Passes the new config to the component to apply. A group applies entry changes "as a keyed diff over child ids", recursing down the tree. |
| `disabled` | Unloads the fiber when set; reloads it when cleared |
| Component revises its own config or disables itself | "has the change written back to its entry" |

## Where firebox 0.4.0 stands

| Paper | Firebox 0.4.0 |
|---|---|
| Provider is a function of metadata | `ctx.provide(Service, factory=make)`; factory receives `consumer.settings` |
| Metadata consulted on every access | `consumer.settings` is a static `dict` computed once when the consumer mounts |
| Carried metadata for an entry and its descendants | `ctx.intercept(Service, settings)` applies to the calling plugin's group and subgroups; an entry cannot carry metadata for itself |
| Declared metadata | Not supported |
| Entry `intercept` field | Not supported |
| Group reconciles changed entry lists as a diff | `apply` replaces the entire group ([issue 10](https://github.com/richardhundt/firebox/issues/10)) |
| Write-back | Not supported; plugins cannot revise their own entries |
| `isolate` | Not supported (covered by G3) |

## Design for G4

```python
class Plugin[C]:
    needs: ClassVar[tuple[type, ...]] = ()
    provides: ClassVar[tuple[type, ...]] = ()
    declares: ClassVar[Mapping[type, Mapping[str, Any]]] = {}
    """Declared metadata: how this plugin intends to use a service it needs."""

    intercept: dict[type, Mapping[str, Any]]
    """Carried metadata for this plugin's entry, set from config or by the caller constructing the plugin."""

class Consumer:
    name: str
    defer: Callable[[Callable[[], object]], None]

    @property
    def settings(self) -> Mapping[str, Any]:
        """Current merged metadata for this consumer, evaluated on every read."""
```

| Component | Behaviour |
|---|---|
| `consumer.settings` | A property that merges metadata on each read, lowest priority first: the consumer's `declares`, `ctx.intercept` settings from each enclosing group top-down, and the consumer entry's own `intercept`. A provider reading it per call sees changes immediately. |
| `ctx.intercept(Service, settings)` | Applies to the group and its descendants as before, but updates now take effect immediately for already-mounted plugins. |
| Entry `intercept` field | `intercept: {"shop.stores:Store": {readonly: true}}` in YAML. Services use `module:Class` syntax like plugins. On a `group` entry it applies to the group; on any other entry it applies to that plugin alone. |
| `apply` | If only an entry's `intercept` changed, it is updated in place without unmounting any plugin. `Applied` gains an `intercepted` field. |

**A single shared service instance cannot be intercepted per caller,** because it has no caller identity. Per-consumer interception therefore requires a factory (the paper's "provider function"). The reference documentation will state this explicitly.

## Design for G5

```python
class GroupOf[C]:
    async def reconfigure(self, config: C) -> bool:
        """Apply updated child entries to the mounted group and return True.
        Return False to replace the entire group when a non-entry setting changed."""

@dataclass(frozen=True)
class Applied:
    added: tuple[str, ...]        # IDs are paths from here on: "acme/store"
    removed: tuple[str, ...]
    replaced: tuple[str, ...]
    updated: tuple[str, ...]
    intercepted: tuple[str, ...]

class Context:
    async def revise(self, config: PluginConfig) -> None: ...   # update this plugin's settings
    async def disable(self) -> None: ...                        # remove this plugin

@dataclass(frozen=True)
class PluginRevised(Told):
    group: Group
    id: str
    config: PluginConfig | None    # None when the plugin disabled itself
```

| Component | Behaviour |
|---|---|
| In-place group reconciliation | `apply` asks a group plugin to accept an updated entry list in place. The group plugin recursively applies the diff to its children, unmounting only changed plugins. Modified included files are detected as before. Closes issue 10. |
| `ctx.revise(config)` | Applies new settings using the same path as `apply` (`reconfigure`, falling back to replacement), then emits `PluginRevised`. |
| `ctx.disable()` | Removes the plugin and emits `PluginRevised` with `config=None`. |
| Write-back | `python -m firebox run` listens to `PluginRevised` and persists the updated `config` or `disabled: true` to the deployment. Embedded kernels listen to the event and persist as needed. |

## Firebox-specific choices (outside the paper)

1. **Write-back destination.** Unlike Cordis's single loader tree, a firebox deployment layers patches over a root file. Write-back targets the unnamed companion patch file beside the root (`firebox.patch.yml` for `firebox.yml`), which the loader already reads automatically for machine-local overrides. The root file and named patch files are never modified; the companion patch file is created if absent.
2. **Service naming in YAML.** Entries reference services as `module:Class`, matching plugin names.
3. **Metadata merge semantics.** Uses `laid_over` (recursive dict merge, overwriting non-mapping values), matching firebox's patch semantics. The paper leaves merge semantics to each key.
4. **API names:** `declares`, `revise`, `disable`, `PluginRevised`, and `Applied.intercepted`.

## Out of scope

- **`isolate`** and moving entries between groups (both belong to G3).
- **Concurrent module loading.** Python's import machinery is synchronous.

## Breaking changes

- **`consumer.settings` is no longer a plain `dict`.** A factory that copied it at mount time still works but will not see subsequent updates.
- **`Applied` reports paths instead of flat IDs.** Top-level paths equal bare IDs, so callers inspecting only top-level plugins are unaffected.
- **`apply` on a modified group** now reports the individual child plugins that changed rather than listing the group ID under `replaced`.

## Build plan

1. G4: make `consumer.settings` live, add `Plugin.declares`, `Plugin.intercept`, YAML `intercept`, and in-place `apply` updates, with rules and tests.
2. G5: implement `GroupOf.reconfigure` and nested `Applied` results, closing issue 10.
3. G5: implement `ctx.revise`, `ctx.disable`, `PluginRevised`, and write-back in `run`.
4. Update the reference and changelog, and release 0.5.0.
5. Verify Tinderbox and Kindling against 0.5.0.
