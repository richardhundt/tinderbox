# Gate

Maps protocol roles and deployment-defined roles to `noun:verb` scopes. Standalone component: it has no concept of principals and knows nothing about the resources its scopes protect.

## Scope and design principles

- **Protocol roles are gate roles.** Roles defined in loaded protocols serve directly as authorization roles without a separate role mapping layer.
- **Protocol-focused, not a general RBAC system.** The gate is designed specifically around protocol roles; deployments requiring general-purpose RBAC should use an external identity and access system such as Keycloak.
- **Non-protocol scopes are a convenience.** Unqualified roles and `noun:verb` scopes outside protocols are supported so deployments do not have to run a separate authorization system for operational or service roles.
- **No principals inside the gate.** Principal authentication and role bindings live in a separate outer layer ([identity](identity.md)).
- **Replaceable storage.** The grant store is isolated behind a storage protocol so it can be replaced independently of the log and knowledge base stores.
- **Knowledge enforcement lives in a separate layer.** Combining `Gate` and `Knowledge` belongs to `tinderbox.service` (`GatedKnowledge`, [server.md](server.md)) so neither component depends on the other.
- **Own-data (row-level) access is deferred.** Restricting callers to their own records introduces row-level access control and relationship-traversal semantics that are intentionally out of scope here.

## Components

| Component | Responsibility | Dependencies |
|---|---|---|
| `Scopes` | Immutable set of `Scope` (`noun:verb`) rules; answers whether a verb is allowed on a noun. | None. |
| `Gate` | Persists loaded protocol roles and scope grants in a `GrantStore`; validates roles via `validate_role` / `check_role` and scopes via `validate_scope`. | `flint-lang` protocols and caller-supplied nouns. No principals, no entities. |

```python
gate = Gate(SqliteGrantStore.create("grants.sqlite"), nouns=["Order", "Customer"])
await gate.load(refund)                               # register protocol roles

await gate.grant("Refund/support", "Order:read")      # protocol role (Protocol/role)
await gate.grant("loader", "*:write")                 # deployment-defined role

scopes = await gate.scopes("Refund/support")
scopes.allows("read", "Order")                        # True
scopes.require("write", "Order")                      # raises PermissionDeniedError
```

## Scopes

```
Order:read      Return:write      *:read      Order:*      runtime.parked:write      gate.grants:read
```

A verb is `read`, `write`, or `*`. Scopes are strictly additive with no deny rules, so evaluation never depends on grant order. Nouns fall into two categories:

| Noun form | Meaning | Matched by `*` noun wildcard? |
|---|---|---|
| `Order` | Entity-type noun supplied via `gate.nouns` (for the knowledge server, an ontology entity type) | Yes |
| `runtime.parked` | Subsystem-owned noun formatted as `owner.name` | No |

**Prefixed subsystem namespaces.** Previously, non-entity nouns (`ontology`, `grants`, `principals`, `marks`) formed a reserved-word list that ontologies could not reuse. Because ontology entity-type labels never contain a dot, qualifying subsystem nouns with `owner.` prevents namespace collisions, reserves no entity-type names, and ensures `*` matches entity types only.

| Owner | Nouns | Protects |
|---|---|---|
| `knowledge` | `ontology`, `marks` | Replacing the ontology; reading and writing sync marks ([server.md](server.md)) |
| `gate` | `grants` | Roles and scope grants |
| `identity` | `principals` | Principals and their role bindings |
| `runtime` | `log`, `parked`, `consumers` | Operating a runtime deployment ([runtime.md](runtime.md)) |
| `trajectory` | `events` | Reading agent turn trajectories ([trajectory.md](trajectory.md)) |

| Rule | Guarantee |
|---|---|
| SCOPE-1 | A `Scope` has the form `noun:verb` where `verb` is `read`, `write`, or `*`. Malformed strings or unsupported verbs raise `InvalidScopeError`. |
| SCOPE-2 | Permissions are default-deny. `write` does not imply `read`: each verb requires its own scope. |
| SCOPE-3 | `*` matches all entity-type nouns (in the noun position) or both `read` and `write` (in the verb position). |
| SCOPE-4 | A dot-qualified owned noun (`owner.name`) is permitted only by a scope naming it explicitly; a `*` noun wildcard matches entity types only and never matches an owned noun. `Scopes.require(verb, noun)` raises `PermissionDeniedError` (a `PermissionError`) with a consistent message if the action is not permitted. |

## Gate rules

| Rule | Guarantee |
|---|---|
| GATE-1 | Protocol roles are qualified as `Protocol/role` using the protocol's name (for example, `Refund/support`). `Gate` persists the roles of every protocol loaded via `load(protocol)`. Multiple versions of the same protocol share one name, so roles keep their grants across versions and the known role set is the union of all loaded versions. |
| GATE-2 | `grant(role, scope)` grants a scope to a role idempotently; `revoke(role, scope)` removes it. A role with no grants holds an empty `Scopes` set. |
| GATE-3 | Passing a `Protocol/role` that belongs to no loaded protocol to `grant`, `scopes`, `validate_role`, or `check_role` raises `UnknownRoleError`. |
| GATE-4 | An unqualified role name (without `/`) is a deployment-defined role outside any protocol. It holds grants identically and is accepted without lookup. |
| GATE-5 | `validate_scope` accepts `*`, any entity type in `gate.nouns`, or a valid owned noun. An unqualified noun not in `gate.nouns` raises `UnknownNounError`. `gate.nouns` is a plain attribute reassigned when entity types change. |
| GATE-6 | Both loaded protocol roles and grants persist in the `GrantStore`. Reopening a gate over an existing store restores both without re-loading protocols. |
| GATE-7 | `stale()` returns `(role, scope)` grants no longer backed by loaded protocols or active nouns (for example, after `forget(protocol)` or an entity-type removal). It is a diagnostic report only: stale grants do not block operations and can still be removed with `revoke`. |
| GATE-8 | Subsystems declare their owned nouns with the context manager `gate.own(owner, names)`. While active, `validate_scope` raises `UnknownNounError` for any unregistered noun under `owner`, and pre-existing grants on such nouns appear in `stale()`. Nouns under an unregistered owner prefix are not validated. Re-entering `own` with the identical noun set is a no-op; entering with a conflicting set for the same owner raises `ValueError`. |
| GATE-9 | `effective_scopes(role)` returns the `Scopes` currently held by `role`, returning an empty `Scopes()` for an unknown protocol role where `scopes(role)` raises `UnknownRoleError`. |
| GATE-10 | For standalone deployments without a knowledge service, `Gate.create(directory)` and `Gate.open(directory)` manage a directory-backed gate storing grants in `grants.sqlite` with no entity types. The CLI `python -m tinderbox.gate` provides `create`, `load`, `grant`, `revoke`, and `grants` without requiring a token. |

## Persistence (`GrantStore` and `SqliteGrantStore`)

`GrantStore` is a `typing.Protocol` with methods `grant`, `revoke`, `scopes`, `grants`, `learn`, `forget`, `roles`, and `close`. It persists roles and scopes as opaque strings without interpreting them. `SqliteGrantStore` is the built-in SQLite backend: two `WITHOUT ROWID` tables (`grants` and `roles`) in a database file owned exclusively by the store (schema version `FORM = 2`).

`tests/gate/grant_rules.py` defines the contract suite that every `GrantStore` implementation must pass; `tests/gate/test_sqlite_grants.py` runs it against `SqliteGrantStore`.

| Rule | Guarantee |
|---|---|
| GRANT-1 | Grants are unique `(role, scope)` pairs; inserting a duplicate is idempotent. `scopes(role)` returns a role's scopes sorted lexicographically. |
| GRANT-2 | `revoke(role, scope)` deletes a grant; revoking an absent grant is a no-op. |
| GRANT-3 | `grants()` lists every `(role, scope)` pair in sorted order. |
| GRANT-4 | Closing and reopening a store preserves both its grants and its loaded protocol roles. |
| GRANT-5 | `SqliteGrantStore` owns its file exclusively (two tables: `grants` and `roles`). `SqliteGrantStore.open` raises `InvalidGrantStoreError` if the file is not a valid SQLite grant store matching `APPLICATION_ID` and schema version `FORM` (2). |
| GRANT-6 | `learn` adds roles for a protocol and `forget` removes them. Forgetting a protocol leaves existing grants in place so they can be inspected via `stale()` and revoked explicitly. |

## Design choices

| Choice | Rationale and trade-off |
|---|---|
| `Gate` persists loaded protocol role names in the store rather than keeping `Protocol` objects in memory. | A standalone server without a host has no caller passing protocol definitions on startup, and grants only need role names. This reversed the initial build, which required protocols to be passed to every `Gate` constructor. |
| Protocol roles are keyed by protocol name (`Refund/support`), not content hash. | Matches the agreed `Protocol/role` format and preserves role grants across protocol revisions. Trade-off: two coexisting versions of the same protocol share the same grants. |
| Callers pass valid entity-type nouns to `Gate`, and grants on unknown nouns raise `UnknownNounError`. | Catches typos like `Ordr:read` that would otherwise fail silently. Because `tinderbox.gate` does not import `tinderbox.knowledge`, the caller supplies `nouns`. |
| Owned nouns under an unregistered owner prefix are not validated. | The `tinderbox.service` CLI does not run the runtime, yet operators grant `runtime.parked:read` from it. A running deployment registers its owned nouns via `gate.own(...)`, enabling HTTP validation and `stale()` detection. Trade-off: a misspelled owned noun such as `runtime.parkd:read` is accepted offline and grants nothing. |
| `effective_scopes(role)` returns an empty `Scopes()` for unknown protocol roles. | The runtime allows roles from its protocols to act even if the gate has not loaded that protocol; checking permissions returns no scopes rather than raising `UnknownRoleError`. |
| Unqualified role names (no `/`) are not validated against a registry. | Supports deployment-defined non-protocol roles without maintaining a separate role table. Trade-off: a misspelled deployment role receives no scopes and is denied safely rather than rejected at check time. |
| `write` does not imply `read`. | Write-only services such as data loaders do not need read access. |
| `stale()` returns diagnostic data and `revoke` skips validation. | Follows Principle 11: cross-component checks return data rather than blocking. Stale grants authorize nothing active and must remain revocable. |
| Subclass hooks `check_role` and `validate_scope` encapsulate validation. | Keeps default validation straightforward while allowing subclasses to customize role or scope rules. |
| No per-property scopes and no deny rules. | Omitted from the initial scope grammar. Per-property rules such as `Customer.email:read` can be added later without breaking the syntax. |

**Corrected, 2026-12-02.** The first build included a `Gated` wrapper inside `tinderbox.gate` typed with `Any` to wrap a knowledge base. That preserved "no component imports another" in letter only: the gate still depended on the shape of entities, links, and changes, and its tests required `tinderbox.knowledge`. That wrapper is now `GatedKnowledge` in `tinderbox.service` with concrete types, and `tinderbox.gate` and its tests have zero references to `tinderbox.knowledge`.

## Known limits

- **No own-data (row-level) access control.** Scopes apply to an entire noun: `Refund/customer` with `Order:read` can read every `Order`. Row-level access control is deferred; neither tool-level filtering nor row-level policies are implemented.
- **Not used by the host for turn submission.** Who may submit to the host as a given role remains a host concern (point 6 of the founding note). Since 2026-12-04, the runtime does use `Gate` to authorize deployment operations.
- **No per-owner wildcard.** `runtime.*:read` is not valid; each owned noun must be granted explicitly.
- **Single backend implemented.** The `GrantStore` contract suite tests `SqliteGrantStore`; no second database backend has been tested against it yet.
