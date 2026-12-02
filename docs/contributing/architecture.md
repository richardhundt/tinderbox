# Architecture

The packages of Tinderbox, what each may import, where state lives, and how a turn and a request move through them.

**Status, 2026-12-02:** describes the code at that day. The proposals of the first days, and how they changed, are in [the founding note](../founding.md).

## Three kinds of package

Richard, 2026-12-02: "My goal is to build this up in loosely coupled pieces that have a *clear separation of concerns* so that we don't end up with the same spaghetti we had before." And of the server: "Again, two layers. Separate concerns."

| Kind | What it is | Imports | Keeps a store |
|---|---|---|---|
| **Piece** | One concern, behind a port if it keeps state | No other package of Tinderbox | Its own |
| **Service** | A combination of pieces. Every refusal that the combination needs is here. | Pieces | None |
| **Surface** | Carries a service to its callers. It decides nothing. | Services, and the pieces' data and errors | None |

Nothing imports upward. `tests/test_pieces.py` holds each row, and also that a service and a surface open no database.

```text
 surfaces    rest (HTTP)        tools (an agent in process) ──reads the turn of──▶ fillers
                 └──────────────────┴───────────────────┐
                                                        ▼
 service     service  (KnowledgeService, GatedKnowledge, Administration)
                │              │              │
                ▼              ▼              ▼
 pieces      knowledge       gate         identity         log        host        fillers
                │              │              │              │
 stores      knowledge.     grants.      principals.     log.sqlite
             sqlite         sqlite       sqlite
```

The host and the fillers have no service over them yet. The examples under `examples/` put them together with a log.

## Plugins

Richard, 2026-12-02: "If it doesn't have a feature, it should be easy to add plugins (see Cordis from DeepSeek)."

`tinderbox.kernel` mounts plugins from a deployment file, a YAML list of entries with patches over it. A plugin says which services it needs and provides, and what it registers is undone when it is unmounted ([kernel.md](../kernel.md)).

- **The kernel is a piece** and imports no other package. **No piece imports it:** a package is made mountable by a plugin beside it, in a service or a surface. So the knowledge base, the gate and identity do not know that there is a kernel.
- **An extension is a plugin of another package,** named in the deployment file. It needs a service (`KnowledgeService`, `RestApp`) and adds to it through that service's own methods.

```text
 tinderbox.yml ──▶ kernel ──mounts──▶ knowledge-server ──provides──▶ KnowledgeService
                                      rest ──needs it, provides──▶ RestApp
                                      about (a deployment's own) ──adds a route to──▶ RestApp
                                      webserver ──serves──▶ RestApp, once all are mounted
```

## The packages

| Package | Kind | Its concern | Port and first store | Imports beside the standard library |
|---|---|---|---|---|
| `tinderbox.log` | Piece | A durable list of JSON values: append, read from an offset, wait | `Log`, `SqliteLog` | Nothing |
| `tinderbox.host` | Piece | The record of each role that it runs, as the log folded through flint-lang's engine; dispatch by the log; retries and parked turns | Uses a log through its port | flint-lang |
| `tinderbox.fillers` | Piece | What fills a role: a person's form, the agent harness, the decision filler; their prompts | None | flint-lang, Pydantic AI, Jinja |
| `tinderbox.knowledge` | Piece | Given an ontology, entities and their relationships; lists in PostgREST's syntax; a search by trigrams | `Store`, `SqliteStore` | Pydantic |
| `tinderbox.gate` | Piece | The scopes of each role of a protocol | `GrantStore`, `SqliteGrantStore` | flint-lang |
| `tinderbox.identity` | Piece | Who is asking, in which role: principals, keys, tokens | `PrincipalStore`, `SqlitePrincipalStore` | PyJWT, pwdlib |
| `tinderbox.kernel` | Piece | Plugins, the services between them, and a deployment as a YAML file | None | Pydantic, PyYAML |
| `tinderbox.service` | Service | The knowledge base, the gate and identity together; its plugin | None | flint-lang, Pydantic |
| `tinderbox.rest` | Surface | The service over HTTP; its plugins | None | FastAPI, Pydantic, flint-lang, uvicorn |
| `tinderbox.tools` | Surface | The service as tools of the agent harness, each of which reads | None | Pydantic AI |

The engine, the language and the verifier are flint-lang's. It is used as a library and is not copied.

[architecture/primitives.yaml](architecture/primitives.yaml) has the same system as a small map of primitives, in five groups, each with the roots of its code and the decision records that shape it. It is a vocabulary for saying what a change touches; this document and the ones under `docs/` say how each part behaves.

## Where state lives

Every durable thing is in a piece's store, and each store is one file that no other piece opens. No table of one is joined with another's, and nothing commits two of them together.

| Store | Holds | Marked as its own by |
|---|---|---|
| The log | Entries, each with an offset. An entry never changes. | An application id in the file |
| The knowledge store | Entities, the cells of their properties, links, the search index, and the ontology as a document | The same |
| The grant store | Grants, and the roles of the protocols that were loaded | The same |
| The principal store | Principals, the hash of each key, the roles of each | The same |

A deployment of the knowledge server is a directory with the last three and `token.secret`, which tokens are signed with. There are no tenants: whoever wants two deployments runs two.

**Swapping a database** is another class with the methods of a port. The rules of each port are functions that take "make me an empty store", so the same rules run against any store.

## The forms that pieces share

Pieces couple through data, not imports.

| Form | Whose | Used between |
|---|---|---|
| Protocol document, record, transaction, outcome, template, sent message | flint-lang | The host, the fillers, the gate (role names) |
| Entry `host.entry/1`, and the turn entry `host.turn/1` | The host | The host and the log; a consumer of the log |
| The turn: a role's templates and its record | The host makes it | The host's dispatcher and a filler. Each of the two pieces declares the form; neither imports the other's. |
| Ontology, entity, link, change, parsed query | The knowledge base | The service and the surface |
| Scope `noun:verb`, role `Protocol/role` | The gate | The service; identity keeps a role as text |
| Claims: principal, role, expiry | Identity | The service and the surface |

## Two flows

### A turn

```text
 the log ──entry──▶ host: fold into the role's record ──▶ dispatcher: is a message enabled?
                                                              │ yes: a turn
                                                              ▼
                                           filler (a function, a person, a model)
                                                              │ one transaction, or nothing
                                                              ▼
                              host: flint-lang's engine decides ──accepted──▶ the log
```

- **A filler proposes, the engine decides.** A filler is handed a turn: the templates of its role and its role's record. It has no other effect.
- **Dispatch runs by the log.** An entry changes a role's record; a role with a message enabled is asked. The dispatcher may delay and never chooses whether a role sends.
- **A turn that fails** is retried by a policy when the failure is transient, and parked for an operator when it is permanent or the attempts run out. A parked turn is an entry in the log.

### A request to the knowledge server

```text
 HTTP request ──▶ rest: bearer token, Pydantic body
                    │
                    ▼
                 service.claims(token) ──▶ identity: who, in which role
                 service.seen(role)    ──▶ gate: the scopes of the role, now
                    │
                    ▼
                 GatedKnowledge: does a scope allow it?  ── no ──▶ Refused ──▶ rest: 403
                    │ yes
                    ▼
                 knowledge base ──▶ its store
```

- **The same service object serves an agent's tools in process,** with no HTTP between. `KnowledgeTools(service)` is handed to the agent harness; each call is made as the role of the turn and goes through `service.seen(role)` ([tools.md](../tools.md)).
- **The scopes are read at each request,** so a grant that is taken is gone from the next one.
- **The operator** works on the directory from a shell and is asked for no token: `python -m tinderbox.service`.

## What is not built

| Not built | Where it stands |
|---|---|
| Plugins for the log, the host and the fillers | The kernel is built and mounts the knowledge server; nothing combines the host side yet, so it has no plugin |
| A step in the host before a message is sent or received | Needed by transaction signing; waits for Richard's word, since it could refuse a message on receipt |
| Extensions: A2A, MCP, AG-UI, transaction signing | Named by Richard as extensions; none is built |
| The bridge from the host's log to the knowledge base | Step 6 of the order of work in the founding note |
| A second log on Kafka; transport between two hosts | Step 7 |
| An agent writing to the knowledge base | On purpose: a tool reads, and a turn's one effect is the message that it sends. What a message makes true is the bridge's to write. |
| A service over the host and the fillers | The examples do the wiring |
| Access to one's own data | Parked by Richard: "That leads inevitably to row-level access control" |
| The host using the gate for who may submit as a role | Open point 6 of the founding note |
| A second store for any port | The ports are held by rules as tests |
