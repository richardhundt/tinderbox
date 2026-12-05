# Shape: isolation for each service (G3)

**Status, 2026-12-05:** built on Richard's word ("Yes, build it"), in firebox (commit `9f07f92`, under "Unreleased" in its changelog) and in Tinderbox's `mount` plugin. Not released: it goes out with the next firebox release, together with the work that follows. "As built" at the end lists where the build differs from this shape. The shape follows [the gap analysis](firebox-cordis-gaps.md), G3. The paper is the authority: arXiv 2608.25512, sections 3.2.3, 4.4 ("Isolation"), 5.1.2 and 5.2.1 ("Managed realms"). A choice that the paper does not reach is marked as firebox's own.

Richard's rule decides the default: the paper's behaviour is the default, and another behaviour is an option or an addition.

## What the paper has

**Realms (Definitions 24 and 25).** Each context has a realm table, which maps a key to a realm. A key that the table does not name resolves to its own realm, which every context shares. A read looks the key up in the table and then reads the value of that realm.

- `isolate(key, realm)` derives a context whose table assigns that realm to the key and inherits the rest. With no realm given, the realm is new.
- "Two contexts that assign different symbols to the same key resolve to independent bindings."
- One key has one possible provider *within a realm* (section 4.4).
- The paper names what isolation is for: "multi-tenant systems, testing environments, and component sandboxes".

**In the loader (section 5.2.1).** An entry has an `isolate` field, with two scoping rules for each key:

| Value | Meaning |
|---|---|
| `true` | "A local realm, private to the entry and tagged by its id" |
| a string | "A global realm shared by every entry naming that string" |

A group is not a scope in the paper. `@cordisjs/group` "takes a list of child entries as its configuration and loads them as a subgroup", and nothing more.

## Where firebox 0.5.0 stands

| Paper | Firebox 0.5.0 |
|---|---|
| A service is visible in the whole tree unless a context isolates it | A group hides every service that one of its plugins provides. Nothing is visible to a sibling group or to the group above. |
| Isolation is chosen for each key | It cannot be chosen: a group isolates all of its services, always |
| Two entries share a realm by naming it | Not possible. Two groups share a service only when its provider is above both. |
| A leaf entry can be isolated | Not possible: only a group is a scope |
| A group is a list of entries | A group is a list of entries and a scope at once, so a group cannot be used only to organise entries or to include a file |

## The shape

```python
class Plugin[C]:
    isolate: Mapping[type, bool | str] | bool = {}
    """The realms of this plugin's entry: for each service, True for a realm
    of the entry's own, or the name of a realm that is shared by name.
    For a plugin that mounts a group it holds for the group."""

class Context:
    async def group(self, plugins, *, name=None, root=None,
                    isolate: Mapping[type, bool | str] | bool = {}) -> Group: ...

class Group:
    def realm(self, service: type) -> object:
        """The realm in which a plugin of this group reads and provides the service."""
```

| Piece | What it does |
|---|---|
| One store for the kernel | The kernel keeps each provided service under its type and its realm. Today each group has a store of its own. |
| Resolution | A plugin reads and provides a service in the realm that its own entry names; or else the realm of its group; or else that of the group above, and so on; or else the service's shared realm. |
| The default | Nothing is isolated. A plugin of a group provides into the realm that the group inherits, so a sibling group and the group above see the service. |
| `isolate: {Store: true}` | A realm for `Store` that is private to that entry: for a group entry, to the group and the groups below it. |
| `isolate: {Store: "eu"}` | The realm named `eu`, which every entry of the kernel that names it shares. |
| `Clash` | Two plugins that provide one service *in one realm*. A start checks this for the whole tree of declared groups. |
| An entry's `isolate` in the deployment file | `isolate: {"shop.stores:Store": true}`. The service is named as under `intercept`. |
| `apply` on a changed `isolate` | The kernel replaces the entry, and the plugins that depend on the moved service follow by the rules of the lifecycle. |

## Choices that are firebox's own

1. **A shorthand, `isolate: true`,** on a group entry and on `ctx.group`. It gives every service that a plugin of the group provides a realm of the group's own. That is today's behaviour in one word, as an option. The paper has no shorthand: there, each key is named.
2. **Tinderbox's `mount` plugin isolates in its own code.** A `mount` entry is an app of its own under a path, so its plugin asks for `isolate=True` when it mounts its group. Deployment files with `mount` entries do not change. A plain `group` entry follows the paper's default.
3. **Events keep their scope.** An event still reaches the group that fired it, the groups above and the groups below, and never a sibling (KERNEL-20). The paper has no events, and this is not part of G3.
4. **`apply` replaces an entry whose realms changed.** The paper's loader reassigns realms in place (Algorithm 7), and its algorithm reloads the entry's fiber as well. A replacement reaches the same end state.
5. **A realm's name is global to the kernel,** as in the paper.

## What goes

- **`GroupOf.needed`.** Today a `group` entry declares the needs of its entries, so that the kernel mounts it after their providers. Since 0.4.0 each plugin waits for its own services, so the group needs nothing.
- **The log line "provides X for its group, in place of the one above"** is written only for a service that the group isolates.

## What it breaks

- **Every deployment in which a group and another group, or the top level, provide the same service.** Under the new default that is a `Clash`. Each such group entry needs `isolate: true`, or the services named.
- **Firebox's own tests of groups** (KERNEL-17 to KERNEL-21 and KERNEL-27), which rest on a group hiding its services. KERNEL-18 changes its statement.
- **Tinderbox:** nothing in its deployment files, by choice 2. Its `mount` plugin and one test of two runtimes in two groups change.
- It needs a release, 0.6.0.

## The order of building

1. The store by realm, the resolution, `Clash` within a realm, and `Group.realm`. The existing tests of groups run with `isolate=True`, to show that today's behaviour is still there as an option.
2. The default, with new tests: a group that shares its services; a realm that two groups share by name; a leaf entry that is isolated.
3. The entry's field, `ctx.group(..., isolate=)`, and `apply`.
4. The reference, the changelog, and the release.
5. Tinderbox's `mount` plugin, and Kindling.

## As built

Steps 1 to 3 and 5 are built, and the reference and the changelog of step 4 are written. The rules are KERNEL-46 and CONFIG-13 in firebox's reference, with tests of the same numbers.

| Where the build differs from the shape | What it is |
|---|---|
| `plan` refuses a `Clash` across groups | The shape names only a start. `plan` now runs the same check over the whole tree of declared groups before it prints. |
| A group that a plugin builds in code is checked when it is mounted | A start can check only the groups that a plugin declares before it is mounted (`declared_group`), as before. |
| The log line | `'acme/store' provides Store in a realm of its own`, or `in the realm 'eu'`. The shape kept the old wording "in place of the one above" for an isolated service. A realm is not "above" anything, so the old wording no longer fits. |
| The message of `Unmet` | `'x' needs Bell, and no plugin provides it`, at every level. The old message named the group and "any group above". |
| `Group.realm(service)` returns `None` for the shared realm | The shape left the value open. |
| The shorthand reads what a group provides at each use | With `isolate: true`, a service is the group's own while a plugin of the group declares it in `provides`. When such a plugin is added to a running group, the plugins of the group that read it from the realm above are then mounted again against the group's provider (KERNEL-27, as before). |

Tinderbox: `MountedGroup` sets `isolate = True` in its class, and the test of two runtimes in two `group` entries gives each entry `isolate=True`. No deployment file changed. Kindling's deployment has no group that provides a service twice, and its suite passes unchanged.
