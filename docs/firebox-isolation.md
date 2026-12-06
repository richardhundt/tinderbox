# Design note: per-service realm isolation (G3)

**Status, 2026-12-05:** implemented in firebox (commit `9f07f92`) and in Tinderbox's `mount` plugin, and released in firebox 0.6.0 alongside G6 and G7. The "As built" section at the end lists where the implementation differs from this design. Follows [firebox-cordis-gaps.md](firebox-cordis-gaps.md), G3. The Cordis paper is the authority: arXiv 2608.25512, sections 3.2.3, 4.4 ("Isolation"), 5.1.2, and 5.2.1 ("Managed realms"). Choices outside the paper are marked as firebox's own.

Following the Cordis-baseline principle, the paper's behaviour is the default, and any alternative is opt-in or additive.

## What the paper specifies

**Realms (Definitions 24 and 25).** Every context carries a realm table mapping service keys to realms. Any key omitted from the table resolves to its default shared realm visible across all contexts. Lookups resolve the key in the realm table first, then fetch the binding for that realm.

- `isolate(key, realm)` derives a context assigning `realm` to `key` while inheriting all other entries. Omitting `realm` allocates a fresh private realm.
- "Two contexts that assign different symbols to the same key resolve to independent bindings."
- Each key has at most one provider *within a given realm* (section 4.4).
- The paper motivates isolation for "multi-tenant systems, testing environments, and component sandboxes".

**In the loader (section 5.2.1).** Entries support an `isolate` field with two scoping rules per key:

| Value | Meaning |
|---|---|
| `true` | "A local realm, private to the entry and tagged by its id" |
| string | "A global realm shared by every entry naming that string" |

In the paper, a group is not an isolation boundary. `@cordisjs/group` "takes a list of child entries as its configuration and loads them as a subgroup", and nothing else.

## Where firebox 0.5.0 stands

| Paper | Firebox 0.5.0 |
|---|---|
| Services are visible across the entire tree unless isolated | Groups hide every service provided by their plugins; nothing is visible to siblings or parent groups |
| Isolation is configured per key | Groups isolate all of their services unconditionally |
| Entries share a realm by naming it | Unsupported; two groups can share a service only if its provider lives above both |
| Leaf entries can be isolated | Unsupported; only groups act as scopes |
| Groups are plain entry lists | Groups bundle organization with isolation, so they cannot be used purely to organize entries or include files |

## Design

```python
class Plugin[C]:
    isolate: Mapping[type, bool | str] | bool = {}
    """Realms for this entry: per service, True allocates a private realm
    and a string joins a named shared realm. On a group plugin, this applies
    to the entire group."""

class Context:
    async def group(self, plugins, *, name=None, root=None,
                    isolate: Mapping[type, bool | str] | bool = {}) -> Group: ...

class Group:
    def realm(self, service: type) -> object:
        """Return the realm in which plugins in this group read and provide the service."""
```

| Component | Behaviour |
|---|---|
| Single kernel-wide registry | The kernel stores provided services keyed by `(service_type, realm)` rather than giving each group a separate store. |
| Resolution order | A plugin resolves a service in the realm declared on its own entry, falling back to its group's realm, then ancestor groups upward, and finally the service's default shared realm. |
| Default | No isolation. A plugin inside a group provides into its inherited realm, making the service visible to sibling and parent groups. |
| `isolate: {Store: true}` | Allocates a private realm for `Store` scoped to that entry (and for a group entry, its descendants). |
| `isolate: {Store: "eu"}` | Joins the global named realm `"eu"`, shared with every other entry in the kernel naming `"eu"`. |
| `Clash` | Raised when two plugins provide the same service *within the same realm*. Checked across the entire tree of declared groups at startup. |
| YAML `isolate` field | `isolate: {"shop.stores:Store": true}`, using the same `module:Class` syntax as `intercept`. |
| `apply` on changed `isolate` | Replaces the entry; dependent plugins react automatically via the fiber lifecycle. |

## Firebox-specific choices

1. **`isolate: true` shorthand** on group entries and `ctx.group`. Isolates every service provided within the group into a group-private realm, preserving firebox 0.5.0's behaviour as a one-line opt-in. The paper has no shorthand and requires listing each key explicitly.
2. **Tinderbox's `mount` plugin isolates in code.** Because a `mount` entry hosts a self-contained sub-application under a URL prefix, it passes `isolate=True` when creating its group. Existing deployment files with `mount` entries do not change; plain `group` entries adopt the paper's shared default.
3. **Events keep their existing tree scoping.** Events still propagate to the emitting group, its ancestors, and its descendants, never to siblings (KERNEL-20). The paper has no event bus, so this is outside G3.
4. **`apply` replaces entries whose realms change.** The paper's loader reassigns realms in place (Algorithm 7) and reloads the fiber anyway; replacing the entry reaches the same final state.
5. **Named realms are kernel-global,** matching the paper.

## Removals

- **`GroupOf.needed`.** Previously, `group` entries aggregated child needs so the kernel mounted them after external providers. Since 0.4.0 every plugin waits independently for its own dependencies, so `GroupOf.needed` is obsolete.
- **The log line `"provides X for its group, in place of the one above"`** is emitted only for services isolated by the group.

## Breaking changes

- **Deployments where sibling groups (or a group and the top level) provide the same service** will now raise `Clash` under the shared default. Such groups must add `isolate: true` or isolate specific services.
- **Firebox's group tests** (KERNEL-17 through KERNEL-21 and KERNEL-27) assume implicit group isolation; KERNEL-18's statement changes.
- **Tinderbox:** deployment files are unaffected (choice 2). Its `mount` plugin and one test running two runtimes in two groups require updates.
- Requires a minor release: 0.6.0.

## Build plan

1. Implement the `(type, realm)` registry, realm resolution, per-realm `Clash` checks, and `Group.realm`. Run existing group tests with `isolate=True` to verify backward-compatible opt-in behaviour.
2. Switch to the shared default and add tests for cross-group service sharing, named shared realms, and isolated leaf entries.
3. Add YAML `isolate`, `ctx.group(..., isolate=)`, and `apply` handling.
4. Update the reference and changelog, and release.
5. Update Tinderbox's `mount` plugin and verify Kindling.

## As built

Steps 1 to 3 and 5 are implemented, and the reference and changelog (step 4) are updated. Firebox's reference defines rules KERNEL-46 and CONFIG-13 with matching tests.

| Difference from design | Implemented behaviour |
|---|---|
| `plan` rejects cross-group `Clash` | The design only mentioned startup; `plan` now runs the same tree-wide check over declared groups before printing. |
| Dynamic groups built in code are checked on mount | Startup can inspect only groups declared statically via `declared_group`, as before. |
| Log message wording | Logs `'acme/store' provides Store in a realm of its own` or `in the realm 'eu'`. The old wording `"in place of the one above"` no longer fits because realms are not hierarchical. |
| `Unmet` error message | Uniformly reports `'x' needs Bell, and no plugin provides it` at every level, dropping references to the group and `"any group above"`. |
| `Group.realm(service)` return value | Returns `None` for the default shared realm (left unspecified in the design). |
| Dynamic evaluation of `isolate: true` | Under `isolate: true`, a service belongs to the group's private realm whenever any plugin in the group declares it in `provides`. Adding such a plugin to a running group remounts existing consumers in the group against the group's new provider (preserving KERNEL-27). |

In Tinderbox, `MountedGroup` sets `isolate = True` on the class, and the test with two runtimes in two `group` entries passes `isolate=True` to each. No deployment files changed. Kindling's deployment has no duplicate service providers across groups, so its test suite passes unchanged.
