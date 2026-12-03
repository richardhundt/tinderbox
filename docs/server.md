# The knowledge server

A knowledge base for agents: entities and relationships held to an ontology, behind the scopes of a role, with sign-in, over REST. Two layers over three pieces.

**Status, 2026-12-02:** built on Richard's word ("Okay, build it"). Richard has not reviewed the rules. On 2026-12-03 the app stopped belonging to this service: sign-in is identity's, the routes below are the plugin `knowledge-routes`, and the scopes of a role moved from `GET /me` to `GET /scopes` ([runtime.md](runtime.md), "Over HTTP").

## What Richard asked for

- "to build a stand-alone knowledge database, where the ontology is loaded into it and persists, has the auth layer in front of it and presents a REST endpoint for its surface."
- "My goal is to build this up in loosely coupled pieces that have a *clear separation of concerns* so that we don't end up with the same spaghetti we had before. `GatedKnowledge` must combine `Gate` and `Knowledge` somehow, so a fourth thing that can act as a server for a 'knowledge base for agents' that is practical, has a clean design so that you can swap out storage backends later would be nice."
- "we'd have the knowledge server be a service component which does the combining but knows nothing about HTTP, and we have a thin HTTP layer which uses FastAPI's DI to get a handle on that service object, handles all the HTTP input/output with a Pydantic typed self-documenting API, and dispatches to the service object. Again, two layers. Separate concerns. Wiring it all together can happen in `lifespan`".
- On the HTTP module that the knowledge piece had: "I would move it out completely. It is insufficient as an HTTP layer because it is insecure".
- "FastAPI has building blocks for all this", with its guide to OAuth2 with a password and JWT.

## The layers

| Kind | Package | Its concern | Imports | Keeps a store |
|---|---|---|---|---|
| Piece | `tinderbox.knowledge` | Entities and links held to an ontology | No package of Tinderbox | Its own |
| Piece | `tinderbox.gate` | The scopes of each role | No package of Tinderbox | Its own |
| Piece | `tinderbox.identity` | Who is asking, in which role | No package of Tinderbox | Its own |
| Service | `tinderbox.service` | The three together: what a read and a write take, who administers | The pieces | None |
| Surface | `tinderbox.rest` | HTTP in, HTTP out | The service; the pieces' data and errors | None |

The service and the surface each have a plugin beside them, so that a [kernel](kernel.md) can mount them from a deployment file and another plugin can add to them.

Nothing imports upward, and `tests/test_pieces.py` holds each row.

A request goes down through them:

1. **The surface** takes the bearer token from the header and the body as a Pydantic model.
2. **Identity** reads the token: a principal and one role.
3. **The gate** gives the scopes of that role, as they are then.
4. **`GatedKnowledge`** lets the read or the write through to the knowledge base, or refuses it.
5. **The surface** turns the answer, or the refusal, into a status and a body.

## The service

```python
with KnowledgeService.open("deployment") as service:
    token = await service.token("desk-agent", key, "Refund/support")
    claims = await service.claims(token.text)
    seen = await service.seen(claims.role)          # the knowledge, as that role may see it
    await seen.find("Order")
```

It knows no HTTP. The HTTP surface uses it, and so do the tools of an agent in the same process, through the same object: [tools.md](tools.md).

| Member | What |
|---|---|
| `KnowledgeService(knowledge, gate, identity)` | Made from the three pieces, whatever their stores are. |
| `create(directory, ontology)`, `open(directory)` | The usual case: a directory with a SQLite file for each store, and the secret. The one place that names SQLite. |
| `token`, `claims` | Signing in, and reading a token. |
| `seen(role)` | A `GatedKnowledge`: the knowledge base behind the role's scopes. |
| `administer(role)` | A `GatedAdministration`: the administration behind the role's scopes. |
| `administration` | The operator's: the same methods, and nobody is asked. |

**Another database** is three other stores handed to the pieces:

```python
KnowledgeService(KnowledgeBase(PostgresStore(...)), Gate(PostgresGrantStore(...), nouns=()), Identity(PostgresPrincipalStore(...), Tokens(secret)))
```

### A deployment in a directory

| File | Whose |
|---|---|
| `knowledge.sqlite` | The knowledge base's: entities, links, and the ontology |
| `grants.sqlite` | The gate's: grants, and the roles of the protocols that were loaded |
| `principals.sqlite` | Identity's: principals, the hashes of their keys, their roles |
| `token.secret` | What tokens are signed with. Made at `create`; only its owner can read it. |

### What a read and a write take

`GatedKnowledge(knowledge, scopes)` has the methods of a knowledge base. What the scopes allow, the knowledge base answers as it would answer anyone. What they do not is `Refused`, a `PermissionError`, raised before the knowledge base is asked.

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
| VIEW-9 | A merge takes the scope to write its type. A mark is kept by who has `marks:write` and read by who has `marks:read`, each by its name: a `*` for the noun is every entity type and does not reach the marks. A batch that is refused keeps no mark. |

### The administration

Three nouns are the service's own. An entity type cannot have one of these names.

| Scope | Lets a role |
|---|---|
| `ontology:write` | Replace the ontology |
| `grants:read` | See the roles, the grants, and what is stale |
| `grants:write` | Load and forget a protocol; grant and revoke |
| `principals:read` | See the principals and their roles |
| `principals:write` | Add, rekey and remove a principal; bind and unbind |
| `marks:read`, `marks:write` | Read and keep a mark: the place of whoever writes facts from somewhere else, the [bridge](bridge.md) for one |

**A scope names one of these nouns itself.** `*:write` is every entity type and none of these. Otherwise whoever may write every type could grant itself the rest.

A protocol is loaded from its document by flint-lang's loader: refused unless a verdict in it shows the protocol safe.

| Rule | |
|---|---|
| SERVICE-1 | A deployment is a directory with a file for each store and a secret that only its owner reads. It is opened with nothing handed over. A directory that has things is not made into one. |
| SERVICE-2 | A principal signs in and sees the knowledge as its role may. A grant that is taken is gone from the next view, with the same token. |
| SERVICE-3 | The administration is behind three nouns of its own, each method behind one. |
| SERVICE-4 | A star is every entity type and none of the service's own nouns; and those nouns say nothing of the knowledge. |
| SERVICE-5 | The ontology is replaced when what is there fits it, and the nouns of the gate follow. A type with a name of the service's own is refused. |
| SERVICE-6 | A protocol is loaded with its verdict. A principal is bound to a role that the gate has. A token whose role is gone is read, and its role is `RoleGone`. |
| SERVICE-7 | A service is made from the pieces, whatever their stores are; then it does not close them. |
| SERVICE-8 | The operator's commands do the same from a shell. |

### The operator's commands

Whoever can write the files of a deployment is its operator. Nothing here asks for a token; this is how the first principal is made.

```bash
python -m tinderbox.service create DIR --ontology ontology.json
python -m tinderbox.service load DIR refund.protocol.json
python -m tinderbox.service grant DIR Refund/support Order:read
python -m tinderbox.service add DIR desk-agent            # prints the key, this once
python -m tinderbox.service bind DIR desk-agent Refund/support
```

Also: `ontology`, `replace`, `forget`, `roles`, `revoke`, `grants`, `stale`, `rekey`, `remove`, `unbind`, `principals`.

## The HTTP surface

```python
app = create_app(lambda: KnowledgeService.open("deployment"))     # tinderbox.rest
```

```bash
python -m tinderbox.rest DIR --port 8765          # on uvicorn; /docs has the page of the API
```

- **`lifespan` does the wiring.** The service is made when the app starts and closed when it ends. Nothing is opened at import.
- **Or a kernel does.** As plugins, `knowledge-server` opens the service and provides its identity, `rest` provides the app with its sign-in, `knowledge-routes` adds these routes, another plugin adds routes of its own, and `webserver` serves it: [kernel.md](kernel.md). Then the app is `app_over(identity, services, routers)`, over a service that its plugin closes.
- **A route gets what it needs from FastAPI's dependencies:** `Service`, `Caller` (the claims of the token), `Seen` (the knowledge as the caller's role may see it), `Admin`. Each of the last three is behind `OAuth2PasswordBearer`, so a request with no token is 401 before any route.
- **It decides nothing.** A route hands over what was sent and returns what came back. `errors.py` says which status each named error is.
- **Signing in is OAuth2's password form** (`OAuth2PasswordRequestForm`): `username` is the principal, `password` its key, and `scope` names the one role. The "Authorize" button of the documentation page works for a principal with one role.

| Route | | Takes |
|---|---|---|
| `POST /token` | A token for a name, a key and a role | The key |
| `GET /me` | Who is asking, and in which role | A token |
| `GET /scopes` | The scopes of the caller's role now | A token |
| `GET /ontology` | The ontology | A token |
| `GET /entities/{type}` | A list, in PostgREST's syntax | `Type:read` |
| `GET`, `PUT`, `PATCH`, `DELETE /entities/{type}/{id}` | One entity | As the table above |
| `GET`, `PUT`, `DELETE /links` | Links by `type`, `source_type` and `source_id`, `target_type` and `target_id` | As the table above |
| `GET /search?q=` | The search, with `type`, `limit` and `least` | A token; answers of what may be read |
| `POST /batch` | A list of changes, whole or not at all: `put`, `patch`, `merge`, `delete`, `link`, `unlink` | What each change takes |
| `PUT /ontology` | Replace the ontology | `ontology:write` |
| `GET /roles`, `POST /protocols`, `DELETE /protocols/{name}` | The roles; load and forget a protocol | `grants:read`, `grants:write` |
| `GET /grants`, `GET /grants/stale`, `PUT`, `DELETE /grants` | The grants | `grants:read`, `grants:write` |
| `GET`, `POST /principals`, `DELETE /principals/{name}` | The principals. The key comes back once, in the answer to `POST`. | `principals:read`, `principals:write` |
| `POST /principals/{name}/key` | Another key | `principals:write` |
| `PUT`, `DELETE /principals/{name}/roles` | Bind and unbind | `principals:write` |

| Status | When | The error |
|---|---|---|
| 401, with `WWW-Authenticate: Bearer` | No token, no good token, a wrong name or key | `BadToken`, `BadCredentials` |
| 403 | The scopes do not allow it; the principal may not act in the role; the role is gone | `Refused`, `NotBound`, `RoleGone` |
| 404 | No such entity, role or principal | `NotFound`, `UnknownRole`, `UnknownPrincipal` |
| 409 | The name of a principal is taken | `NameTaken` |
| 400 | A list's query is not in the syntax or the ontology does not bear it; a role must be named | `QueryParseError`, `QueryValidationError`, `RoleNeeded` |
| 422 | What was sent does not fit: the ontology, a scope, a protocol document. With `misfits` when an ontology is refused for what is there. | `Unfit`, `DoesNotFit`, `NotAScope`, `UnknownNoun`, `RuleBroken` |

The body of each is `{"error": the name, "why": what it says}`.

| Rule | |
|---|---|
| REST-1 | The ontology and one entity. |
| REST-2 | A list is asked for in PostgREST's syntax, with `select=*` as a client of it sends. |
| REST-3 | `PUT` replaces, `PATCH` sets, `DELETE` removes. |
| REST-4 | A write that does not fit the ontology is 422 with what is wrong, and the body cannot name another entity than the path. |
| REST-5 | Links by their type and either end. |
| REST-6 | The search gives entities with their scores, the best first. |
| REST-7 | A batch is made whole or not at all. |
| REST-8 | Each request is answered through the scopes of its role as they are then: a grant that is taken is gone from the next request, and a role that is gone is 403. |
| REST-9 | Signing in is OAuth2's password form, and every other route takes the token. A wrong key and a name that there is not are 401 in the same words. |
| REST-10 | The administration over HTTP: protocols and grants, principals and their keys, the ontology. |
| REST-11 | The API says what it is: every body and answer is a named model, and no route but the sign-in is open. |
| REST-12 | The service is opened when the app starts and closed when it ends. |

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| The secret that signs tokens is a file in the directory, mode 0600, made at `create`. | Nothing to configure, and it survives a restart. It is in no store, so a store can move to another database. The cost: whoever reads the directory can make tokens. FastAPI's guide keeps it in configuration; `KnowledgeService(…, Identity(store, Tokens(secret)))` takes it from wherever a deployment keeps it. |
| The administration's nouns must be named; `*` does not reach them. | So "may write every type" is not "may grant itself anything". |
| The operator's commands ask for no token. | Somebody makes the first principal. Whoever can write the files could change them anyway. |
| `load` takes a protocol's document and asks flint-lang's loader, which wants a verdict. | The founding note: a protocol is loaded only with a safe verdict. The gate itself only needs the names of the roles. |
| `GatedAdministration` is a second class with the same methods, as `GatedKnowledge` is. | Every refusal is in the service, so a second surface is held to the same rules. The cost: each method is written twice. |
| A role that is gone is 403, `RoleGone`, and the token is still read. | The token says truly who is asking. What changed is the gate. |
| The token request is the OAuth2 form, with the role in `scope`. | It is what `OAuth2PasswordBearer` and the documentation page expect. The cost: `scope` carries a role, where OAuth2 means a permission by it. |
| A plain `ValueError` is 422. | Each refusal of the pieces for what was sent is a `ValueError` with a name. The cost: a fault of ours that raises one is answered 422 and not 500. |
| The routes of the knowledge base moved here as they were. | They were written against the `Knowledge` interface. The knowledge piece has no HTTP now. |

## Known limits

- **No access to one's own data.** A scope is for a whole type. Parked by Richard.
- **The host does not use any of this.** Who may submit as a role is still the host's own question.
- **One process.** The gate's nouns are set in the process that replaced the ontology; another process over the same directory has the old ones until it starts again.
- **HTTP, not HTTPS.** A key and a token travel as they are; what encrypts the connection stands in front.
- **No list of what happened:** who read what, who granted what. The knowledge base has no history either.
- **SQLite only is built.** The service is made from pieces over any store; no second store exists.
