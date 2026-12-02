# The gate

What a role may read and write in the knowledge base. It stands in front of one, with the same methods.

**Status, 2026-12-02:** built on Richard's word ("Build the gate"). Richard has not reviewed the rules. Access to one's own data is parked by him and is not here.

## What Richard settled

- **A role of a protocol is the role of the gate.** "Why can't they just mean the same thing? If agents are principals anyway..."
- **It is not a general system of access rules.** "the RBAC system for our purposes is not general. It's designed to load and work with protocols. Otherwise go use Keycloak or something else."
- **Scopes outside a protocol are a convenience.** "it may be a convenience to also allow support for `noun:verb` scopes that aren't tied to protocols so that you don't *have to* run another auth system."
- **The gate knows no principal.** "Yes, the gate doesn't need them. Some outer layer does". Signing is by a principal, and is checked against who plays which role, before the gate.
- **Its store is its own.** "each storage layer should be cleanly replaceable by a different store without interfering with the other two."
- **Parked:** "Okay, park the own-data access, I need to think about it. That leads inevitably to row-level access control with all the complications as to what that means for relationship traversal."

## The three parts

| Part | What it is | What it knows |
|---|---|---|
| `Scopes` | A set of scopes, each `noun:verb`. One question: may this verb be done to this noun? | Nothing else. |
| `Gate` | The roles of the protocols in force, and the scopes granted to each, kept in a `GrantStore`. | Protocols and nouns. No principal, no entity. |
| `Gated` | A knowledge base as some scopes let it be seen: the same methods, fewer answers. | The form of the knowledge base's data. It imports nothing of it. |

```python
gate = Gate(SqliteGrantStore.create("grants.sqlite"), nouns=["Order", "Customer"], protocols=[refund])

await gate.grant("Refund/support", "Order:read")     # a role of a protocol, by its protocol's name
await gate.grant("Refund/support", "Customer:read")
await gate.grant("loader", "*:write")                 # a name outside any protocol

seen = Gated(knowledge, await gate.scopes("Refund/support"))
await seen.get("Order", "O-1")                        # as the knowledge base answers it
await seen.put("Order", {...})                        # Refused: it takes Order:write
```

## Scopes

```
Order:read      Return:write      *:read      Order:*
```

The noun is an entity type of the ontology. The verb is `read` or `write`. `*` stands for every noun, or for both verbs. There is no scope that takes away, so the answer never depends on an order of statements.

| Rule | |
|---|---|
| SCOPE-1 | A scope is a noun and a verb, `noun:verb`. Text that is not in that form, or with a verb that there is not, is `NotAScope`. |
| SCOPE-2 | What no scope allows is not allowed. To write is not to read: each takes a scope of its own. |
| SCOPE-3 | `*` is every noun, or both verbs. |

## The gate

| Rule | |
|---|---|
| GATE-1 | A role is a role of a protocol, by the name of its protocol: `Refund/support`. The gate has the roles of the protocols that it is given. Two versions of a protocol have one name, so a role keeps its grants from one to the next. |
| GATE-2 | A grant gives a role a scope, and the same again is one grant. A revoke takes it. A role with no grant has no scope. |
| GATE-3 | A role that no loaded protocol has is `UnknownRole`: for a grant, and when its scopes are asked. |
| GATE-4 | A name with no `/` is outside any protocol. It holds scopes in the same way, and it is not checked. |
| GATE-5 | A scope names a noun that the gate was given, or `*`. Another is `UnknownNoun`. |
| GATE-6 | The grants are in the store. The protocols and the nouns are given each time a gate is made. |
| GATE-7 | `stale()` gives the grants that the protocols and the nouns no longer bear. It is a finding: nothing is refused for it, and a revoke removes such a grant. |

## The store

`GrantStore` is a port: `grant`, `revoke`, `scopes`, `grants`. It keeps a role and a scope as text and reads neither. `SqliteGrantStore` is the first: one table, in a file that is its alone.

`tests/gate/grant_rules.py` has the rules that every grant store is held to; `test_sqlite_grants.py` runs them for SQLite.

| Rule | |
|---|---|
| GRANT-1 | A grant is a role and a scope, and the same again is one. The scopes of a role come in the order of their text. |
| GRANT-2 | A grant that is revoked is gone. To revoke one that is not there is no error. |
| GRANT-3 | Each grant is listed, in order. |
| GRANT-4 | A store that is opened again has its grants. |
| GRANT-5 | The SQLite file is the store's alone: one table, and a file that is not a grant store is refused, the knowledge base's file too. |

## The view

`Gated(knowledge, scopes)` has the methods of a knowledge base. What the scopes allow, the knowledge base answers as it would answer anyone. What they do not is `Refused`, a `PermissionError`, raised before the knowledge base is asked.

| Asked | It takes |
|---|---|
| `get`, `find`, `search` of a type | `Type:read` |
| `search` with no type | Nothing. It is the search of the types that may be read. |
| `links` | Each link that comes back has two ends that may be read. An end that is named must be one. |
| `neighbours` | The entity may be read. The neighbours that come back may be read. |
| `put`, `delete` | `Type:write` |
| `patch` | `Type:write` and `Type:read`: the whole entity comes back. |
| `link`, `unlink` | `Source:write` and `Target:read` |
| `apply` | What each change takes. A patch in a batch takes the write alone: nothing comes back. |
| `ontology` | Nothing. It is the whole ontology. |

| Rule | |
|---|---|
| VIEW-1 | A read takes the scope to read its type. It is refused before the knowledge base is asked, so who may not read a type does not learn which of its entities there are. |
| VIEW-2 | What the scopes allow is answered as the knowledge base answers it. |
| VIEW-3 | A search of no type is the search of the types that may be read, in the one order of a search. |
| VIEW-4 | A link is seen by who may read both of its ends. |
| VIEW-5 | A write takes the scope to write its type, and gives no read. |
| VIEW-6 | A link is written by who may write its source and read its target. |
| VIEW-7 | A batch with one change that is refused is refused whole, and nothing is written. |
| VIEW-8 | A view has the scopes that it was made with. |
| VIEW-9 | Over HTTP each request is answered through the scopes of its role, and a refusal is 403. |

## Putting it in front

**Over HTTP.** The knowledge base's app takes a `view`: a request in, the knowledge for that caller out. With a gate it is three lines. `who` is the outer layer's: it says who is asking and in which role, and it is not built here.

```python
async def view(request: Request) -> Knowledge:
    role = await who(request)                       # the outer layer: "Refund/support"
    return Gated(knowledge, await gate.scopes(role))

app = create_app(view)
```

**For a filler.** A filler fills one role, so its tools read through `Gated(knowledge, await gate.scopes("Refund/support"))`, made for each turn. Nothing puts a filler's tools and the knowledge base together yet.

**With an access system of its own.** A deployment that runs one hands over the scopes that it gave, and needs no gate: `Gated(knowledge, Scopes(token.scopes))`.

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| `Gated` is in this piece and imports nothing of the knowledge base. It reads the form of its data: the `type` of an entity and of each end of a link, the `op` of a change, the `label` of an entity type, the `score` of what a search finds. | Principle 2: pieces couple through data, not imports. The cost: its methods are typed `Any` where a value only passes through. A caller that holds it as `Knowledge` has the types; pyright accepts the one for the other. |
| The gate is given the protocols each time it is made, and does not keep them. | The host is given them the same way, and one copy cannot differ from another. The cost: a deployment hands them over at each start. |
| A role is named by the name of its protocol, not by its hash. | `Refund/support` is what was said. A new version of a charter keeps the grants of its roles. The cost: two versions in force cannot differ in what a role may read. |
| The gate is given the nouns, and a grant on another is refused. | A grant on `Ordr` would allow nothing and say nothing. The piece does not import the ontology, so the deployment hands it the labels. |
| A name with no `/` is not checked. | It is the convenience for a caller outside any protocol, and there is no list to check it against. The cost: a name that is written wrong has no scope and is refused everywhere, which is safe and not loud. |
| A link has no noun of its own. It is seen by who may read both ends, and written by who may write its source and read its target. | No second list of grants to keep beside the first: who may read orders and customers sees who placed what. A link to a type that may not be read would say which of its entities there are. The cost: a link cannot be kept from one who may read both of its ends. |
| To write is not to read, and `patch` takes both. | A loader writes and need not see. `patch` gives the whole entity back, which is a read; `put` gives back only what was written. |
| A read that names a type is refused; one that names none gives what may be read. | A search or a list of links over "everything" has an answer for every caller. The cost: a caller with no scope gets an empty answer there, not a refusal. |
| The whole ontology is shown to every caller. | Which types there are is in the charter and the documents anyway. Narrowing it would mean making an ontology here. |
| A view keeps the scopes that it was made with. | One read of the store for each request or turn, and a view that cannot change under a caller. The cost: a revoke is felt by the next view, not by one that is held. |
| `stale()` is a finding, and `revoke` checks nothing. | Principle 11: a check across pieces returns data. A grant that has gone stale allows nothing that there is, and must still be removable. |
| No scope for one property, and no scope that takes away. | Left out when the form was agreed. `Customer.email:read` has room in the form. |

## Known limits

- **No access to one's own data.** A scope is for a whole type: `Refund/customer` with `Order:read` reads every order. Parked by Richard; neither narrowing in a tool nor a rule by row is decided.
- **No principal and no sign-in.** Who is asking, and in which role, is the outer layer's, and nothing is built for it. The test of the HTTP surface lets a header stand for it.
- **The host does not use it.** Who may submit as a role is still the host's own question; whether it takes the same form is open (point 6 of the founding note).
- **Grants are made from Python only.** No HTTP surface and no command line for them.
- **A search of no type costs one search for each type that may be read,** when not every type may be.
- **One store is built.** The port is held by rules as tests; no second database has run them.
