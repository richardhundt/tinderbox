# The gate

The scopes of each role. A piece of its own: it knows no principal, and nothing of what its scopes guard.

**Status, 2026-12-02:** built on Richard's word ("Build the gate"), and changed the same day when the knowledge server was built ("Okay, build it"): the view that stood in front of a knowledge base moved out of this piece into the service ([server.md](server.md)), and the gate now keeps the roles that it has loaded. Richard has not reviewed the rules. Access to one's own data is parked by him and is not here.

## What Richard settled

- **A role of a protocol is the role of the gate.** "Why can't they just mean the same thing? If agents are principals anyway..."
- **It is not a general system of access rules.** "the RBAC system for our purposes is not general. It's designed to load and work with protocols. Otherwise go use Keycloak or something else."
- **Scopes outside a protocol are a convenience.** "it may be a convenience to also allow support for `noun:verb` scopes that aren't tied to protocols so that you don't *have to* run another auth system."
- **The gate knows no principal.** "Yes, the gate doesn't need them. Some outer layer does". That layer is [identity](identity.md).
- **Its store is its own.** "each storage layer should be cleanly replaceable by a different store without interfering with the other two."
- **Where it meets the knowledge base is not here.** "`GatedKnowledge` must combine `Gate` and `Knowledge` somehow, so a fourth thing". That is the service.
- **Parked:** "Okay, park the own-data access, I need to think about it. That leads inevitably to row-level access control with all the complications as to what that means for relationship traversal."

## The parts

| Part | What it is | What it knows |
|---|---|---|
| `Scopes` | A set of scopes, each `noun:verb`. One question: may this verb be done to this noun? | Nothing else. |
| `Gate` | The roles of the protocols that were loaded, and the scopes granted to each, kept in a `GrantStore`. | Protocols, and the nouns that it is handed. No principal, no entity. |

```python
gate = Gate(SqliteGrantStore.create("grants.sqlite"), nouns=["Order", "Customer"])
await gate.load(refund)                               # the roles of a protocol

await gate.grant("Refund/support", "Order:read")     # a role of a protocol, by its protocol's name
await gate.grant("loader", "*:write")                 # a name outside any protocol

scopes = await gate.scopes("Refund/support")
scopes.allows("read", "Order")                        # True
scopes.need("write", "Order")                         # Refused: no scope lets a caller write Order
```

## Scopes

```
Order:read      Return:write      *:read      Order:*      runtime.parked:write      gate.grants:read
```

The verb is `read` or `write`. There is no scope that takes away, so the answer never depends on an order of statements. A noun is one of two kinds:

| Noun | What | `*` for the noun |
|---|---|---|
| `Order` | An entity type, which the gate was handed: for the knowledge server, a type of the ontology | Reaches it |
| `runtime.parked` | Somebody's own: the name of whose it is, a dot, and its name there | Does not reach it |

**Decided by Richard, 2026-12-04:** "let's use prefixes to keep the namespaces clean." Before, the nouns that are no entity type (`ontology`, `grants`, `principals`, `marks`) were a list of reserved words that no ontology could use, and it was about to grow by the runtime's three. The label of an entity type has no dot, so with the owner before a dot the two kinds never meet, nothing is kept back from an ontology, and "a `*` is every entity type" is said by the form.

| Owner | Its nouns | Guards |
|---|---|---|
| `knowledge` | `ontology`, `marks` | Replacing the ontology; the place of whoever writes facts from elsewhere ([server.md](server.md)) |
| `gate` | `grants` | The roles and the grants |
| `identity` | `principals` | The principals and their roles |
| `runtime` | `log`, `parked`, `consumers` | Operating a deployment ([runtime.md](runtime.md)) |
| `trajectory` | `events` | Reading what the agents did in each turn ([trajectory.md](trajectory.md)) |

| Rule | |
|---|---|
| SCOPE-1 | A scope is a noun and a verb, `noun:verb`. Text that is not in that form, or with a verb that there is not, is `NotAScope`. |
| SCOPE-2 | What no scope allows is not allowed. To write is not to read: each takes a scope of its own. |
| SCOPE-3 | `*` is every noun, or both verbs. |
| SCOPE-4 | A noun with a dot is somebody's own, and only a scope that names it allows it: a `*` for the noun is every entity type and no such noun. `Scopes.need(verb, noun)` is `Refused`, a `PermissionError`, for what is not held, in one form of words for whoever asks. |

## The gate

| Rule | |
|---|---|
| GATE-1 | A role is a role of a protocol, by the name of its protocol: `Refund/support`. The gate has the roles of the protocols that it loaded. Two versions of a protocol have one name, so a role keeps its grants from one to the next, and the roles of a name are those of each version that was loaded. |
| GATE-2 | A grant gives a role a scope, and the same again is one grant. A revoke takes it. A role with no grant has no scope. |
| GATE-3 | A role that no loaded protocol has is `UnknownRole`: for a grant, and when its scopes are asked. |
| GATE-4 | A name with no `/` is outside any protocol. It holds scopes in the same way, and it is not checked. |
| GATE-5 | A scope names an entity type that the gate was given, a noun that is somebody's own, or `*`. A noun with no dot that is no entity type is `UnknownNoun`. `nouns` is a plain member, set again when the types change. |
| GATE-6 | The roles and the grants are in the store: a gate over a store that is opened again has both, with no protocol handed over. |
| GATE-7 | `stale()` gives the grants that the protocols and the nouns no longer bear, after a protocol is forgotten or a noun is gone. It is a finding: nothing is refused for it, and a revoke removes such a grant. |
| GATE-8 | Whoever owns nouns tells the gate which there are, `gate.own(owner, names)`, until its block is left: a scope on another noun of that owner is then `UnknownNoun`, and a grant from before on one is stale. The nouns of an owner that the gate was not told of are not checked. The same names again are no error; other names for an owner that has some are. |
| GATE-9 | `held(role)` is what a role holds now: its scopes, and none for a role that the gate does not have, where `scopes(role)` is `UnknownRole`. |
| GATE-10 | A gate has a directory of its own, for a deployment with no knowledge service: `Gate.create(directory)` and `Gate.open(directory)`, with the grants in `grants.sqlite`. It has no entity types. `python -m tinderbox.gate` has `create`, `load`, `grant`, `revoke` and `grants` for it, and asks for no token. |

## The store

`GrantStore` is a port: `grant`, `revoke`, `scopes`, `grants`, and `learn`, `forget`, `roles`. It keeps roles and scopes as text and reads neither. `SqliteGrantStore` is the first: two tables, in a file that is its alone.

`tests/gate/grant_rules.py` has the rules that every grant store is held to; `test_sqlite_grants.py` runs them for SQLite.

| Rule | |
|---|---|
| GRANT-1 | A grant is a role and a scope, and the same again is one. The scopes of a role come in the order of their text. |
| GRANT-2 | A grant that is revoked is gone. To revoke one that is not there is no error. |
| GRANT-3 | Each grant is listed, in order. |
| GRANT-4 | A store that is opened again has its grants and its roles. |
| GRANT-5 | The SQLite file is the store's alone: two tables, and a file that is not a grant store is refused. |
| GRANT-6 | The roles of a protocol are kept, added to, and forgotten. Forgetting them leaves the grants. |

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| The gate keeps the roles of the protocols that it loaded, by name, and not the protocols. | A server with no host has nobody to hand it the protocols at each start. A role's name is all that a grant needs. This reverses the first build, where the protocols were given each time a gate was made. |
| A role is named by the name of its protocol, not by its hash. | `Refund/support` is what was said. A new version of a charter keeps the grants of its roles. The cost: two versions in force cannot differ in what a role may read. |
| The gate is handed the nouns, and a grant on another is refused. | A grant on `Ordr` would allow nothing and say nothing. The piece does not import the ontology, so whoever makes the gate hands it the names. |
| A noun of an owner that the gate was not told of is not checked. | The shell commands of the knowledge service do not know the runtime, and a grant on `runtime.parked` is made from there. A deployment that runs tells its gate of the runtime's nouns, so a grant over HTTP is checked, and `stale()` finds one that was written wrong. The cost: from a shell, `runtime.parkd:read` is taken and allows nothing. |
| `held(role)` gives none for a role that the gate does not have. | The runtime lets a role of its protocols act whether or not the gate has loaded the protocol; asked what such a role may operate, the answer is nothing, not an error. |
| A name with no `/` is not checked. | It is the convenience for a caller outside any protocol, and there is no list to check it against. The cost: a name that is written wrong has no scope and is refused everywhere, which is safe and not loud. |
| To write is not to read. | A loader writes and need not see. |
| `stale()` is a finding, and `revoke` checks nothing. | Principle 11: a check across pieces returns data. A grant that has gone stale allows nothing that there is, and must still be removable. |
| No scope for one property, and no scope that takes away. | Left out when the form was agreed. `Customer.email:read` has room in the form. |

**Corrected, 2026-12-02.** The first build had `Gated` in this piece: a knowledge base behind some scopes, coupled to the knowledge base by the form of its data alone and typed `Any`. That kept "no piece imports another" in letter only: the gate knew what an entity, a link and a change look like, and its tests needed the knowledge piece. It is `GatedKnowledge` in the service now, with real types, and this piece and its tests name nothing of the knowledge base.

## Known limits

- **No access to one's own data.** A scope is for a whole noun: `Refund/customer` with `Order:read` reads every order. Parked by Richard; neither narrowing in a tool nor a rule by row is decided.
- **The host does not use it for who may submit as a role,** which is still the host's own question (point 6 of the founding note). The runtime does use it, since 2026-12-04, for who may operate a deployment.
- **No `*` within an owner:** `runtime.*:read` is no scope. Each noun is named.
- **One store is built.** The port is held by rules as tests; no second database has run them.
