# Shape: interception at each use, and the loader (G4 with G5)

**Status, 2026-12-05:** the shape, written by Claude on Richard's word ("Continue with G4 and G5"), and built the same day on his "Yes, build it". It is released as firebox 0.5.0 (commit `bcfc487`, on PyPI), which closed issue 10. Tinderbox's and Kindling's tests pass on it with no change. Firebox's rules KERNEL-44, KERNEL-45, CONFIG-11 and CONFIG-12 are new, and KERNEL-31 and KERNEL-38 changed.

What was built differs from the shape below in four places:

- **`Plugin.reconfigure` can return an `Applied`.** A plugin that mounts a group returns what changed inside its group this way, and the kernel adds it to its own result under the group's id. The shape gave `GroupOf.reconfigure` a plain `bool`.
- **`Applied` is defined in `firebox.plugin`,** because `Plugin.reconfigure` names it. `from firebox import Applied` is unchanged.
- **`PluginRevised` carries the plugin's name as a path,** `acme/store`, and the write-back puts a plugin of a group under the group's `config.entries` in the patch file.

- **A patch changes the entries of a group by their ids.** Before, the list under `entries` in a patch replaced the group's whole list, so a write-back for a plugin inside a group would have removed the group's other plugins.

The shape as it was shown:

Written before anything was built. It follows [the gap analysis](firebox-cordis-gaps.md), G4 and G5. The paper is the authority: arXiv 2608.25512, sections 3.2.3, 5.1.2, 5.2.1 and 6.3, read again for this. A choice that the paper does not reach is marked as firebox's own.

## What the paper has

**Interception (Definitions 26 and 27).** A provider is a function from metadata to a value. A read by a component evaluates it:

    value = provider(declared ⊕ carried)

- *Declared* metadata comes from the component: its specification assigns metadata to each key that it needs.
- *Carried* metadata comes from the context: `ctx.intercept(key, metadata)` derives a context that merges the new metadata onto what it inherited, and the new metadata takes priority.
- The merge is right-biased, "so [the carried metadata] takes priority and can override the component's declaration, letting an enclosing context constrain how a component uses a coeffect without modifying that component".
- The metadata "is consulted only when a binding is accessed". The loader therefore updates an entry's `intercept` "in place", and it "can be installed, reconfigured, or removed at runtime without triggering any reload".

**The loader (section 5.2.1).** An entry records `id`, `url`, `isolate`, `intercept`, `config` and `disabled`. The binding between an entry and its fiber "runs in both directions":

| A change to | What the loader does |
|---|---|
| `id`, `url` | Rebuilds the entry |
| `isolate` | Reassigns the entry's realms |
| `intercept` | Updates it in place, with no reload |
| `config` | Hands it to the component, which decides how to apply it. A group applies it "as a keyed diff over child ids", and this recurses down the tree. |
| `disabled` | Unloads the fiber when set, and reloads it when cleared |
| The component itself revises its configuration, or disables itself | "has the change written back to its entry" |

## Where firebox 0.4.0 stands

| Paper | Firebox 0.4.0 |
|---|---|
| A provider is a function of metadata | `ctx.provide(Service, factory=make)`; the factory receives `consumer.settings` |
| Metadata is consulted at each access | `consumer.settings` is a dict that the kernel computes once, when it mounts the consumer |
| Carried metadata, for an entry and what is under it | `ctx.intercept(Service, settings)`, for the calling plugin's group and the groups below. An entry cannot carry metadata for itself. |
| Declared metadata | Not there |
| The entry's `intercept` field | Not there |
| A group applies a changed list of entries as a diff | `apply` replaces the whole group ([issue 10](https://github.com/richardhundt/firebox/issues/10)) |
| Write-back | Not there. A plugin has no way to revise its own entry. |
| `isolate` | Not there. It is G3. |

## The shape of G4

```python
class Plugin[C]:
    needs: ClassVar[tuple[type, ...]] = ()
    provides: ClassVar[tuple[type, ...]] = ()
    declares: ClassVar[Mapping[type, Mapping[str, Any]]] = {}
    """Declared metadata: how this plugin means to use a service that it needs."""

    intercept: dict[type, Mapping[str, Any]]
    """Carried metadata of this plugin's entry: set from the entry, or by whoever makes the plugin."""

class Consumer:
    name: str
    defer: Callable[[Callable[[], object]], None]

    @property
    def settings(self) -> Mapping[str, Any]:
        """The metadata for this consumer as it is now: computed at each read."""
```

| Piece | What it does |
|---|---|
| `consumer.settings` | A property. Each read merges, lowest priority first: the consumer's `declares`, then what `ctx.intercept` attached in each group from the top down, then the `intercept` of the consumer's own entry. A provider that reads it when it is called sees a change at once. |
| `ctx.intercept(Service, settings)` | As today, for the group and the groups below. A change now reaches plugins that are already mounted. |
| An entry's `intercept` | `intercept: {"shop.stores:Store": {readonly: true}}` in the deployment file. The service is named as a plugin is: `module:Class`. For a `group` entry it applies to the group; for any other entry, to that plugin alone. |
| `apply` | An entry whose `intercept` alone changed is updated in place. `Applied` gains `intercepted`. No plugin is unmounted. |

**A service that is one shared object cannot be intercepted for each caller,** because the object does not know who calls it. Interception therefore needs a factory, which is the paper's "provider function". The reference will say so.

## The shape of G5

```python
class GroupOf[C]:
    async def reconfigure(self, config: C) -> bool:
        """Apply the new entries to the mounted group, and return True.
        Return False, so that the kernel replaces the group, when a setting other than the entries changed."""

@dataclass(frozen=True)
class Applied:
    added: tuple[str, ...]        # ids are paths from here on: "acme/store"
    removed: tuple[str, ...]
    replaced: tuple[str, ...]
    updated: tuple[str, ...]
    intercepted: tuple[str, ...]

class Context:
    async def revise(self, config: PluginConfig) -> None: ...   # this plugin takes new settings
    async def disable(self) -> None: ...                        # this plugin takes itself out

@dataclass(frozen=True)
class PluginRevised(Told):
    group: Group
    id: str
    config: PluginConfig | None    # None when the plugin disabled itself
```

| Piece | What it does |
|---|---|
| Reconciling inside a group | `apply` asks a group plugin to take a new list of entries in place. The group plugin applies it to its own group by the same rules, so the change recurses. Only the plugins that changed are unmounted. A changed included file is found as today. This closes issue 10. |
| `ctx.revise(config)` | The kernel hands the plugin its new settings as `apply` would: `reconfigure`, or else a replacement. It then fires `PluginRevised`. |
| `ctx.disable()` | The kernel removes the plugin, and fires `PluginRevised` with no settings. |
| Write-back | `python -m firebox run` listens to `PluginRevised` and writes the entry's new `config`, or `disabled: true`, to the deployment. A program that runs a kernel itself listens to the event and persists as it sees fit. |

## Choices that are firebox's own, because the paper does not reach them

1. **Where a write-back goes.** A firebox deployment is a root file with patches over it, and the paper's loader has one tree. My choice: the patch beside the root (`firebox.patch.yml` for `firebox.yml`), which the loader already reads unnamed and which holds what is this machine's own. The root file and a named patch are never written. The file is created when it is not there.
2. **How an entry names a service.** `module:Class`, as an entry names a plugin.
3. **The merge.** `laid_over`, which firebox uses for patches: a mapping is merged key by key, and any other value is overwritten. The paper leaves the merge to each key.
4. **The names** `declares`, `revise`, `disable`, `PluginRevised` and `Applied.intercepted`.

## What is out

- **`isolate`,** and an entry that moves between groups. Both are G3.
- **Loading modules concurrently.** A Python import is not asynchronous.

## What it breaks

- **`consumer.settings` is no longer a plain dict.** A factory that copied it at mount keeps working, and sees no later change.
- **`Applied` names paths.** At the top level a path is the id, so a caller that reads ids of top-level plugins is not affected.
- **`apply` on a changed group** returns the plugins that changed inside it, where it returned the group's id under `replaced`.

## The order of building

1. G4: `consumer.settings` as a live read, `Plugin.declares`, `Plugin.intercept`, the entry's field, `apply` updating it in place. Rules with tests.
2. G5: `GroupOf.reconfigure` and the nested `Applied`. Issue 10 closes.
3. G5: `ctx.revise`, `ctx.disable`, `PluginRevised`, and the write-back in `run`.
4. The reference, the changelog, and a release, 0.5.0.
5. Tinderbox and Kindling on the new release.
