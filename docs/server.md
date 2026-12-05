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

The service and the surface each have a plugin beside them, so that a [kernel](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md) can mount them from a deployment file and another plugin can add to them.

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
| VIEW-9 | A merge takes the scope to write its type. A mark is kept by who has `knowledge.marks:write` and read by who has `knowledge.marks:read`, each by its name: a `*` for the noun is every entity type and does not reach the marks. A batch that is refused keeps no mark. |

### The administration

The administration is behind nouns that are the pieces' own, each with the name of its piece before a dot. The label of an entity type has no dot, so no type can have the name of one, and none is kept back from an ontology.

| Scope | Lets a role |
|---|---|
| `knowledge.ontology:write` | Replace the ontology |
| `gate.grants:read` | See the roles, the grants, and what is stale |
| `gate.grants:write` | Load and forget a protocol; grant and revoke |
| `identity.principals:read` | See the principals and their roles |
| `identity.principals:write` | Add, rekey and remove a principal; bind and unbind |
| `knowledge.marks:read`, `knowledge.marks:write` | Read and keep a mark: the place of whoever writes facts from somewhere else, the [bridge](bridge.md) for one |

**A scope names one of these nouns itself.** `*:write` is every entity type and none of these: a noun with a dot is allowed only by a scope that names it ([gate.md](gate.md), SCOPE-4). Otherwise whoever may write every type could grant itself the rest. The runtime has such nouns too, for whoever operates a deployment: `runtime.log`, `runtime.parked`, `runtime.consumers` ([runtime.md](runtime.md)).

A protocol is loaded from its document by flint-lang's loader: refused unless a verdict in it shows the protocol safe.

| Rule | |
|---|---|
| SERVICE-1 | A deployment is a directory with a file for each store and a secret that only its owner reads. It is opened with nothing handed over. A directory that has things is not made into one. Its gate has the entity types as its nouns and is told of the pieces' own; an entity type can have any name. |
| SERVICE-2 | A principal signs in and sees the knowledge as its role may. A grant that is taken is gone from the next view, with the same token. |
| SERVICE-3 | The administration is behind the pieces' own nouns, `knowledge.ontology`, `gate.grants` and `identity.principals`, each method behind one. |
| SERVICE-4 | A star is every entity type and none of the pieces' own nouns; and those nouns say nothing of the knowledge. |
| SERVICE-5 | The ontology is replaced when what is there fits it, and the nouns of the gate follow. |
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
- **Or a kernel does.** As plugins, `knowledge-server` opens the service and provides its identity, `rest` provides the app with its sign-in, `knowledge-routes` adds these routes, another plugin adds routes of its own, and `webserver` serves it: [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md). Then the app is `app_over(identity, services, routers)`, over a service that its plugin closes.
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
| `GET`, `PUT`, `PATCH`, `DELETE /entities/{type}/{id}` | One entity. The id is the rest of the path, so it may have a `/`; a client escapes it as it escapes any part of a path. | As the table above |
| `GET`, `PUT`, `DELETE /links` | Links by `type`, `source_type` and `source_id`, `target_type` and `target_id` | As the table above |
| `GET /search?q=` | The search, with `type`, `limit` and `least` | A token; answers of what may be read |
| `POST /batch` | A list of changes, whole or not at all: `put`, `patch`, `merge`, `delete`, `link`, `unlink` | What each change takes |
| `PUT /ontology` | Replace the ontology | `knowledge.ontology:write` |
| `GET /roles`, `POST /protocols`, `DELETE /protocols/{name}` | The roles; load and forget a protocol | `gate.grants:read`, `gate.grants:write` |
| `GET /grants`, `GET /grants/stale`, `PUT`, `DELETE /grants` | The grants | `gate.grants:read`, `gate.grants:write` |
| `GET`, `POST /principals`, `DELETE /principals/{name}` | The principals. The key comes back once, in the answer to `POST`. | `identity.principals:read`, `identity.principals:write` |
| `POST /principals/{name}/key` | Another key | `identity.principals:write` |
| `PUT`, `DELETE /principals/{name}/roles` | Bind and unbind | `identity.principals:write` |

**The body of `POST /batch`** is a list of changes, applied in order, and the answer is 204. A change is an object with `op`:

```json
[
  {"op": "put",    "type": "Customer", "properties": {"customer_id": "C-1", "name": "Ada"}},
  {"op": "merge",  "type": "Order",    "properties": {"order_id": "O-9", "total": "89.90"}},
  {"op": "patch",  "type": "Order",    "id": "O-9", "properties": {"note": null}},
  {"op": "link",   "source": {"type": "Order", "id": "O-9"}, "type": "placed_by", "target": {"type": "Customer", "id": "C-1"}},
  {"op": "unlink", "source": {"type": "Order", "id": "O-8"}, "type": "placed_by", "target": {"type": "Customer", "id": "C-1"}},
  {"op": "delete", "type": "Order",    "id": "O-8"}
]
```

| `op` | Its members | What it does |
|---|---|---|
| `put` | `type`, `properties`, the identity among them | Makes the entity, or replaces each of its properties |
| `merge` | `type`, `properties`, the identity among them | Sets those properties, and makes the entity when it is not there |
| `patch` | `type`, `id`, `properties` | Sets those properties of an entity that is there; `null` unsets one |
| `delete` | `type`, `id` | Removes the entity, and each link from it and to it |
| `link`, `unlink` | `source` and `target`, each `{type, id}`; `type`, the relationship | Adds or removes a link |

A member that a change does not have is refused. The OpenAPI document of a running deployment has each as a named model (REST-11).

| Status | When | The error |
|---|---|---|
| 401, with `WWW-Authenticate: Bearer` | No token, no good token, a wrong name or key | `BadToken`, `BadCredentials` |
| 403 | The scopes do not allow it; the principal may not act in the role; the role is gone; a write by cookie from a page that is not trusted | `Refused`, `NotBound`, `RoleGone`, `CrossSite` |
| 404 | No such entity, role or principal | `NotFound`, `UnknownRole`, `UnknownPrincipal` |
| 409 | The name of a principal is taken | `NameTaken` |
| 400 | A list's query is not in the syntax or the ontology does not bear it; a role must be named | `QueryParseError`, `QueryValidationError`, `RoleNeeded` |
| 422 | What was sent does not fit: the ontology, a scope, a protocol document. With `misfits` when an ontology is refused for what is there. | `Unfit`, `DoesNotFit`, `NotAScope`, `UnknownNoun`, `RuleBroken` |

The body of each is `{"error": the name, "why": what it says}`.

**An error of a plugin's own gets its status by its base class.** A route that a plugin adds can raise an error class of the plugin's own. The surface answers it with the status of the nearest class, in the error's own line of base classes, that this table knows: a subclass of `PermissionError` gets 403, a subclass of the knowledge base's `NotFound` gets 404, and a subclass of `ValueError` gets 422. The body names the plugin's own class. An error of no such class is a 500 (Kindling's note 025).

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
| REST-13 | The id of one entity is the rest of the path: an id with a `/` in it, escaped by the client, is read, written and removed by its route as any other is. |

## For a page in a browser

Richard, 2026-12-03, of an application with no backend of its own between the page and this API: "a CORS plugin and session handling starts making sense because the browser will be talking directly to the REST surface." And before: "it's not too hard to have a JWT token in a cookie which a browser can then use."

Two plugins, each named by a deployment that wants it ([plugins.md](plugins.md)):

```yaml
- id: session
  name: session                        # POST /session, DELETE /session, and the cookie
- id: cors
  name: cors
  config:
    origins: ["http://localhost:5173"] # the pages of other origins that may call the app
```

```js
// a page at http://localhost:5173, the app at http://localhost:8765
await fetch(api + "/session", { method: "POST", credentials: "include", body: new URLSearchParams({ username, password }) });
const events = new EventSource(api + "/events", { withCredentials: true });   // the browser sends the cookie
```

| Route | | Takes |
|---|---|---|
| `POST /session` | Sign in to a cookie: the form of `POST /token`. Answers who signed in, as `GET /me` does, and not the token. | The key |
| `DELETE /session` | The browser drops the cookie | Nothing |

- **The cookie holds the token of `POST /token`.** A page cannot read it (`HttpOnly`), a page of another site does not send it (`SameSite=Strict`), and it ends when the token does. It is held back to HTTPS when it was set over HTTPS.
- **A request with an `Authorization` header is signed by the header.** With no header, and in a deployment with `session`, it is signed by the cookie. One dependency reads the token for every route (`deps.Bearer`), so an `EventSource`, which can send no header, opens `GET /events`.
- **A write by cookie is taken from a page that the deployment trusts:** one of the app's own origin, or of an origin of `cors`. A browser sends a cookie whoever wrote the page, and `SameSite` holds back another site only: a page at another port of the same host is the same site. The browser says where a page is from in `Sec-Fetch-Site`, an older one in `Origin`, which is held against `Host`. A request with neither was not sent by a browser. What is refused is 403, `CrossSite`.
- **`cors` is Starlette's own middleware,** for the origins of its settings: any method, any header, and the cookie. There is no `*`.
- **`RestApp.wrap(middleware)`** is how a plugin puts something around the app, until it is unmounted.

**One refusal is the surface's.** Every other refusal is a service's or a piece's ([PRINCIPLES.md](../PRINCIPLES.md), tripwire 2). `CrossSite` is about a header of HTTP that no service sees, as the 401 for a request with no token is.

| Rule | |
|---|---|
| SESSION-1 | `POST /session` takes the form of `POST /token` and answers who signed in. The token is in a cookie and not in the answer: a page cannot read it, another site's page does not send it, it is of the path that its app is served under, `/` at the top (MOUNT-2), it ends when the token does, and it is held back to HTTPS when it came over HTTPS. A wrong key is 401 and no cookie. |
| SESSION-2 | The cookie signs a request that has no `Authorization` header, on each route, the stream of events too; a header signs before the cookie. `DELETE /session` has the browser drop it. A cookie with no good token is 401. |
| SESSION-3 | A write by cookie is taken from a page of the app's own origin or of an origin of `cors`, and from what is no browser; otherwise it is 403, `CrossSite`, and nothing is written. Signing in and out are held to the same. A read is not asked, and neither is a write that a header signs. |
| SESSION-4 | `session` needs the app, shares the sessions with it by the name of its cookie and adds the two routes, until it is unmounted. Without it a cookie signs nothing. A subclass changes what reads and writes the cookie. |
| CORS-1 | A page of an origin that the deployment names may call the app: the browser's question before a request is answered, and each answer to that origin says that the page may read it with the cookie, an error's too. No other origin is told so. |
| CORS-2 | `cors` needs the app, shares its origins with it and puts the middleware around it, until it is unmounted. What is put around the app has each answer after the routes; the first that is put is the outermost. An origin is a scheme, a host and a port: a `*`, a path and no origin at all are refused when the deployment is read. |

**Two traps of a browser, which are not ours to change:**

- **`localhost` and `127.0.0.1` are two sites.** A page at `http://localhost:5173` that calls `http://127.0.0.1:8765` is another site's page, so the cookie is neither kept nor sent. Name the same host for both.
- **Cookies are kept by host and not by port.** Two deployments on one host with sessions take two names for the cookie (`cookie:` in the settings of `session`).

## An app under a path of another

A group of a deployment ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Groups") can have an app of its own, with its own sign-in, and the app above serves it under a path. Richard, 2026-12-04: "The effect is the same: prefix or path mount still ends up describing prefixed routes. I'm leaning to the mounting side deciding so that a plugin doesn't need to know where it is mounted or reserve a namespace."

```yaml
- {id: identity, name: identity, config: {directory: who}}
- {id: gate, name: gate, config: {directory: scopes}}
- {id: rest, name: rest}
- {id: webserver, name: webserver}
- id: acme
  name: mount                     # a group of entries, whose app is served under a path of the app above
  config:
    path: /acme
    root: tenants/acme
    include: desk.yml             # names a `rest` of its own, its routes, its identity and its gate; no path
- id: globex
  name: mount
  config: {path: /clients/globex, root: tenants/globex, include: desk.yml}
```

`/turns` of the desk of `acme` is then `/acme/turns`, its sign-in `/acme/token`, and what it says of itself `/acme/openapi.json` and `/acme/docs`. A key and a token of one desk are nothing to the other or to the app above: each has its own identity.

| | |
|---|---|
| `mount` | `tinderbox.rest.MountedGroup`: the plugin `group` with a `path`. It needs the app above. Every service that one of its entries provides is the group's own (`isolate = True` in the plugin's class), so the group's app, sign-in and runtime are not those of the app above. A plain `group` entry shares what its entries provide with the whole deployment unless it says `isolate`. |
| `RestApp.mount(path, app)` | The same from code, until its block is left: for a plugin of a deployment's own that mounts groups while the deployment runs. An app that is mounted or taken away after the app above was built is there, or gone, at the next request. |
| A path | Begins with a slash, does not end with one, and has no part that is empty or of dots. One path, one app. |
| The cookie of a session | Is of the path that its app is served under: a browser sends the cookie of `/acme` to that app and to no app beside it. |
| What is around the app above | Is around each app under it too: `cors` at the top lets its origins call every desk. A desk can name `cors` and `session` of its own as well. |

| | |
|---|---|
| MOUNT-1 | An app is served under a path of another, with its own sign-in: its routes are over its own services, a token of it is nothing to an app beside it or above it, and it describes itself under its path. |
| MOUNT-2 | The cookie of a session is of the path that its app is served under: it is sent there and nowhere beside, and signing out of one app drops that app's cookie. |
| MOUNT-3 | An app is mounted and taken away while the app above is served, and is there or gone at the next request. A path is of the form `/acme`, and is taken once. |
| MOUNT-4 | The entry that mounts a group says the path, and the entries of the group do not. It is mounted after the app above, wherever it is listed. A path that is none, a path that two entries name, and a group with no app of its own fail the entry's plugin: under a strict start they start nothing. |
| MOUNT-5 | A stream of a mounted app ends when the deployment stops, and the server does not wait for it. |

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| The secret that signs tokens is a file in the directory, mode 0600, made at `create`. | Nothing to configure, and it survives a restart. It is in no store, so a store can move to another database. The cost: whoever reads the directory can make tokens. FastAPI's guide keeps it in configuration; `KnowledgeService(…, Identity(store, Tokens(secret)))` takes it from wherever a deployment keeps it. |
| The administration's nouns must be named; `*` does not reach them. | So "may write every type" is not "may grant itself anything". Since 2026-12-04 the form says it: such a noun has its owner before a dot, and a `*` is every entity type. |
| The id of one entity is the rest of the path (2026-12-04). | An id is any text, a protocol's key among them, and a path with `%2F` in it is a path with a `/` by the time a route is looked for. The cost: `/entities/Order/` is the entity with the empty id and no more the list, and `PUT` there makes it; nothing can stand under an entity's path, as `/entities/{type}/{id}/links` would. |
| An app is mounted whole, with its own sign-in, and a router is not given a prefix (2026-12-04). | Richard's lean: whoever mounts decides, and a plugin does not know where it is served. A prefix on a router would put two tenants' routes in one app with one identity. The cost: the app above needs an identity and a gate of its own, also when it only serves others. |
| The operator's commands ask for no token. | Somebody makes the first principal. Whoever can write the files could change them anyway. |
| `load` takes a protocol's document and asks flint-lang's loader, which wants a verdict. | The founding note: a protocol is loaded only with a safe verdict. The gate itself only needs the names of the roles. |
| `GatedAdministration` is a second class with the same methods, as `GatedKnowledge` is. | Every refusal is in the service, so a second surface is held to the same rules. The cost: each method is written twice. |
| A role that is gone is 403, `RoleGone`, and the token is still read. | The token says truly who is asking. What changed is the gate. |
| The token request is the OAuth2 form, with the role in `scope`. | It is what `OAuth2PasswordBearer` and the documentation page expect. The cost: `scope` carries a role, where OAuth2 means a permission by it. |
| A plain `ValueError` is 422. | Each refusal of the pieces for what was sent is a `ValueError` with a name. The cost: a fault of ours that raises one is answered 422 and not 500. |
| A write by cookie is checked by where its page is from, and no token is handed to the page for it. | The browser says it (`Sec-Fetch-Site`), so there is nothing for a page to keep and send back. The cost: a browser too old to send it is held to `Origin` against `Host`, which a proxy that rewrites `Host` breaks. |
| The cookie is taken on every route, a write too. | A page that was loaded again has the cookie and nothing else: were the cookie for reads only, it could not write until its person signed in again. |
| Signing in to a cookie is a route of its own, `POST /session`. | `POST /token` answers as OAuth2 says, with the token in the body; a page that wants no token in its hands asks the other. |
| The cookie is `Secure` when the request came over HTTPS, and there is no setting for it. | A deployment on this machine has no HTTPS, and one behind a proxy is told by the proxy. The cost: behind a proxy that does not say, the cookie is not held back. |
| `cors` allows every method and every header to an origin that it names. | The origin is what is trusted; a list of headers beside it is one more thing to keep in step with the routes. |
| The routes of the knowledge base moved here as they were. | They were written against the `Knowledge` interface. The knowledge piece has no HTTP now. |

## Known limits

- **Three ids that a path does not carry.** A client takes `.` and `..` out of a path before it sends it, so an entity with such an id is not reached by its route: `/entities/Order/.` asks for the list. The empty id is the path with a slash at its end, `/entities/Order/`. And what stands in front of a deployment may change a path on its way: some proxies make `//` one slash, and some refuse `%2F`. An id in a query or a body has none of this: such an entity is read by a list, `?order_id=in.("..")`, and written by `POST /batch`.
- **The app above signs nobody of a mounted app in.** Each app has its own identity; there is no sign-in at the top that is good under a path, and no list of what is mounted.
- **A route of the app above beside a mounted path is found first.** An app at `/acme` is not reached for a path that the app above has itself.
- **No access to one's own data.** A scope is for a whole type. Parked by Richard.
- **The host does not use any of this.** Who may submit as a role is still the host's own question.
- **One process.** The gate's nouns are set in the process that replaced the ontology; another process over the same directory has the old ones until it starts again.
- **A session is for one role.** A person with two roles signs in again, with the key, to change. Nothing changes the role of a session.
- **The OpenAPI document does not say that a cookie signs a request.** It names the bearer token only.
- **Nothing that connects other than by HTTP is signed by the cookie:** a WebSocket would be, by any site's page, and there is none.
- **HTTP, not HTTPS.** A key and a token travel as they are; what encrypts the connection stands in front.
- **No list of what happened:** who read what, who granted what. The knowledge base has no history either.
- **SQLite only is built.** The service is made from pieces over any store; no second store exists.
