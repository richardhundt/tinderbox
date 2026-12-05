# Architecture

The packages of Tinderbox, what each may import, where state lives, and how a turn and a request move through them.

**Status, 2026-12-03:** describes the code at that day. The proposals of the first days, and how they changed, are in [the founding note](../founding.md).

## Three kinds of package

Richard, 2026-12-02: "My goal is to build this up in loosely coupled pieces that have a *clear separation of concerns* so that we don't end up with the same spaghetti we had before." And of the server: "Again, two layers. Separate concerns."

| Kind | What it is | Imports | Keeps a store |
|---|---|---|---|
| **Piece** | One concern, behind a port if it keeps state | No other package of Tinderbox | Its own |
| **Service** | A combination of pieces. Every refusal that the combination needs is here. | Pieces | None |
| **Surface** | Carries a service to its callers. It decides nothing. | Services, and the pieces' data and errors | None |

Nothing imports upward. `tests/test_pieces.py` holds each row, and also that a service and a surface open no database.

```text
 surfaces      rest                     tools                          bridge
               HTTP, for both           an agent in process:           follows the log, and writes
                                        offers its tools to roles      the facts of its messages
                 │        │                 │          │                    │            │
                 ▼        └──────────┐      ▼          └────────┐  ┌────────┘            │
 services    service                 │   (service)             runtime                   │
             KnowledgeService        └──────────────────────▶  Runtime, Toolsets         │
             GatedKnowledge  ◀───────────────────────────────────────────────────────────┘
             Administration
                │         │        │                         │        │         │
                ▼         ▼        ▼                         ▼        ▼         ▼
 pieces      knowledge   gate   identity                    log      host     actors
                │         │        │                         │        │
 stores      knowledge. grants. principals.              log.sqlite  desk.state
             sqlite     sqlite  sqlite                               (the host's read model of the log)
             (and the bridge's mark)

 the kernel, a piece, is imported by each service and surface for its plugin, and by no piece
```

There are two services, and they do not know each other. `tinderbox.service` is the knowledge side: the knowledge base, the gate and identity. `tinderbox.runtime` is the protocol side: the host on a log, an actor for each role, and the dispatcher that asks them ([runtime.md](../runtime.md)). The surfaces are where they meet. `tinderbox.tools` offers the knowledge tools to roles of the runtime. `tinderbox.rest` is HTTP for both: a deployment has the routes of what it names, one identity signs every caller in, and one gate says what each caller's role holds. To operate the runtime takes scopes on its own nouns; the surface asks the gate and hands them to the runtime, which refuses by them. `tinderbox.bridge` follows the runtime's log and writes the facts of its messages to the knowledge service, through the gate ([bridge.md](../bridge.md)).

## Plugins

Richard, 2026-12-02: "If it doesn't have a feature, it should be easy to add plugins (see Cordis from DeepSeek)."

`firebox` mounts plugins from a deployment file, a YAML list of entries with patches over it. A plugin says which services it needs and provides, and what it registers is undone when it is unmounted ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md)).

- **The kernel is a piece** and imports no other package. **No piece imports it:** a package is made mountable by a plugin beside it, in a service or a surface. So the knowledge base, the gate, identity, the log, the host and the actors do not know that there is a kernel.
- **An extension is a plugin of another package,** named in the deployment file. It needs a service (`KnowledgeService`, `RestApp`, `Runtime`, `Toolsets`) and adds to it through that service's own methods: a route, an actor for a role, tools for a role.
- **Starting has three steps:** each plugin is mounted, each is told that all are mounted, and the tasks start. Stopping ends the tasks first and then unmounts.

```text
 tinderbox.yml ──▶ kernel ──mounts──▶ knowledge-server ──provides──▶ KnowledgeService
                                      rest ──needs it, provides──▶ RestApp
                                      about (a deployment's own) ──adds a route to──▶ RestApp
                                      webserver ──serves──▶ RestApp, once all are mounted
                   (since 2026-12-03: rest needs Identity, which knowledge-server or identity provides;
                    since 2026-12-04 it needs a Gate too, which knowledge-server or gate provides;
                    knowledge-routes, runtime-routes and event-routes each add their routes to RestApp;
                    session adds a sign-in to a cookie, and cors puts its middleware around RestApp)

                                      sqlite-log ──provides──▶ Log
                                      sqlite-state ──provides──▶ StateStore
                                      runtime ──needs both, provides──▶ Runtime, Toolsets; runs the dispatcher
                                      knowledge-tools ──offers tools for roles to──▶ Toolsets
                                      agent, decision, function ──each gives one role its actor in──▶ Runtime
```

## The packages

| Package | Kind | Its concern | Port and first store | Imports beside the standard library |
|---|---|---|---|---|
| `tinderbox.log` | Piece | A durable list of JSON values: append, read from an offset, wait | `Log`, `SqliteLog` | Nothing |
| `tinderbox.host` | Piece | The record of each role that it runs, as the log folded through flint-lang's engine; dispatch by the log; retries and parked turns | Uses a log through its port; `StateStore`, `MemoryState`, `SqliteState` for its records | flint-lang |
| `tinderbox.actors` | Piece | What acts as a role: a person's form, the agent harness, the decision actor; their prompts | None | flint-lang, Pydantic AI, Jinja, AG-UI's events |
| `tinderbox.knowledge` | Piece | Given an ontology, entities and their relationships; lists in PostgREST's syntax; a search by trigrams | `Store`, `SqliteStore` | Pydantic |
| `tinderbox.gate` | Piece | The scopes of each role of a protocol | `GrantStore`, `SqliteGrantStore` | flint-lang |
| `tinderbox.identity` | Piece | Who is asking, in which role: principals, keys, tokens | `PrincipalStore`, `SqlitePrincipalStore` | PyJWT, pwdlib |
| `firebox` | A package of its own, from PyPI | The kernel: plugins, the services between them, groups, events, changes to a running deployment, a supervisor for failed plugins, and a deployment as a YAML file. It knows nothing of Tinderbox, and no piece imports it: a service or a surface has a plugin beside it. | None | Pydantic, PyYAML, Typer |
| `tinderbox.trajectory` | Piece | What an agent did inside a turn, by turn and by run, as events of AG-UI: telemetry, from which nothing is decided | `Trajectories`, `SqliteTrajectories` | AG-UI's events |
| `tinderbox.service` | Service | The knowledge base, the gate and identity together; its plugin | None | flint-lang, Pydantic |
| `tinderbox.rest` | Surface | Both services over HTTP: the knowledge routes, the routes over the runtime, sign-in by identity; its plugins | None | FastAPI, Pydantic, flint-lang, uvicorn |
| `tinderbox.runtime` | Service | The log, the host and the actors together: the protocols of a deployment, running; the recorder of what its agents did; its plugins | None | flint-lang, Pydantic AI |
| `tinderbox.tools` | Surface | The knowledge service as tools of the agent harness, each of which reads; its plugin offers them to roles of the runtime | None | Pydantic AI |
| `tinderbox.mcp` | Surface | The tools of an MCP server; its plugin offers them to roles of the runtime and tells the server which turn calls | None | Pydantic AI, fastmcp |
| `tinderbox.bridge` | Surface | The facts of the messages of the log, written to the knowledge service through the gate; its plugin | None: its mark is in the knowledge store | flint-lang, Pydantic |

The engine, the language and the verifier are flint-lang's. It is used as a library and is not copied.

The commands of a package, in its `__main__.py`, are Typer's (since 2026-12-03). That module alone imports Typer, and it is left out of the last column: a package that is used as a library needs none.

[architecture/primitives.yaml](architecture/primitives.yaml) has the same system as a small map of primitives, in five groups, each with the roots of its code and the decision records that shape it. It is a vocabulary for saying what a change touches; this document and the ones under `docs/` say how each part behaves.

## Where state lives

Every durable thing is in a piece's store, and each store is one file that no other piece opens. No table of one is joined with another's, and nothing commits two of them together.

| Store | Holds | Marked as its own by |
|---|---|---|
| The log | Entries, each with an offset. An entry never changes. | An application id in the file |
| The host's state | A row for each role in each enactment: its record, whether it can send, a parked turn. And the mark that the rows are as of: an offset of the log, a digest of the entry before it. | The same |
| The knowledge store | Entities, the cells of their properties, links, the search index, the ontology as a document, and marks: a document under a name, kept with a batch | The same |
| The grant store | Grants, and the roles of the protocols that were loaded | The same |
| The principal store | Principals, the hash of each key, the roles of each | The same |
| The trajectories | The runs of each turn that an agent was asked for, and their events. **Not made from the log, and not needed by it:** telemetry ([decision 0002](decisions/0002-a-trajectory-is-not-in-the-log.md)). | The same |

A deployment of the knowledge server is a directory with the last three and `token.secret`, which tokens are signed with. There are no tenants: whoever wants two deployments runs two.

**The log is the source of truth, and the host's state is a read model of it. So is what the bridge writes.** The state is written after the entry that changed it, keeps its own offset, and is made again from the log when it is lost; the log knows nothing of it (Richard, 2026-12-03: "I actually like your idea that each store keeps its own offset and the log knows nothing about it"). A reader of the log that has an effect elsewhere keeps its place the same way. The bridge keeps its place as a mark in the knowledge store, written with the facts. The knowledge base as a whole is not made from the log: an operator writes to it too. The dispatcher does not wait for the bridge; [record 0001](decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md) says what an agent can and cannot rely on.

**Swapping a database** is another class with the methods of a port. The rules of each port are functions that take "make me an empty store", so the same rules run against any store.

## The forms that pieces share

Pieces couple through data, not imports.

| Form | Whose | Used between |
|---|---|---|
| Protocol document, record, transaction, outcome, template, sent message | flint-lang | The host, the actors, the gate (role names) |
| Entry `host.entry/1`, and the turn entry `host.turn/1` | The host | The host and the log; a consumer of the log |
| The turn: a role's templates and its record | The host makes it | The host's dispatcher and an actor. Each of the two pieces declares the form; neither imports the other's. |
| Ontology, entity, link, change, parsed query | The knowledge base | The service and the surface |
| Scope `noun:verb`, role `Protocol/role` | The gate | The service; identity keeps a role as text |
| Claims: principal, role, expiry | Identity | The service and the surface |

## Two flows

### A turn

```text
 the log ──entry──▶ host: fold into the role's record ──▶ dispatcher: is a message enabled?
                                                              │ yes: a turn
                                                              ▼
                                           actor (a function, a person, a model)
                                                              │ one transaction, or nothing
                                                              ▼
                              host: flint-lang's engine decides ──accepted──▶ the log
```

- **An actor proposes, the engine decides.** An actor is handed a turn: the templates of its role and its role's record. It has no other effect.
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
| A step in the host before a message is sent or received | Needed by transaction signing; waits for Richard's word, since it could refuse a message on receipt |
| Extensions: A2A, AG-UI as a surface, transaction signing | Named by Richard as extensions; not built. MCP is built: the plugin `mcp`. |
| A second log on Kafka; transport between two hosts | Step 7 |
| An agent writing to the knowledge base | On purpose: a tool reads, and a turn's one effect is the message that it sends. What a message makes true is the bridge's to write. |
| `tb`, and an SDK under it | Named by Richard, 2026-12-03: an SDK that wraps the HTTP surface, and a command `tb` over it (`tb serve`, `tb auth login`), with the HTTP surface as the control plane. Not built. |
| A page for a person | The runtime has JSON routes: a role's turns, a message sent as the role, an operator's release. A page needs a session, since a form in a browser cannot carry a bearer token. |
| Access to one's own data | Parked by Richard: "That leads inevitably to row-level access control" |
| Scopes on who may act as a role | A token for a role is the right to act as it (Claude's answer to open point 6 of the founding note, Richard's to overrule). The gate is not asked. |
| A second store for any port | The ports are held by rules as tests |
