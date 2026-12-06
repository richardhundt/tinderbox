# Architecture

The packages of Tinderbox, their import boundaries, where state lives, and how turns and HTTP requests move through the system.

**Status, 2026-12-03:** describes the codebase as of that date (updated as packages were added). Early proposals and how they evolved are documented in [the founding note](../founding.md).

## Three package tiers

Tinderbox is structured into loosely coupled packages with a clear separation of concerns across three tiers: domain components, transport-agnostic services, and thin surfaces.

| Tier | Responsibility | Allowed `tinderbox` imports | Owns persistent store |
|---|---|---|---|
| **Component** | Single concern behind a storage port if stateful | None | Yes (its own) |
| **Service** | Composes components; enforces all cross-component authorization and validation | Components | No |
| **Surface** | Exposes a service to callers; makes no domain policy decisions | Services and components | No |

Imports never point upward. `tests/test_components.py` enforces every row of this table and verifies that no service or surface opens a database directly.

```text
 surfaces      rest                     tools                         bridge                       limits / mcp
               HTTP for both services   in-process agent tools        tails the log and projects   dispatch caps /
                                        offered to protocol roles     message facts to KB          MCP server tools
                 │        │                 │          │                 │            │               │
                 ▼        └──────────┐      ▼          └────────┐  ┌─────┘            │               ▼
 services    service                 │   (service)             runtime                │            (runtime)
             KnowledgeService        └──────────────────────▶  Runtime, Toolsets      │
             GatedKnowledge  ◀────────────────────────────────────────────────────────┘
             Administration
                │         │        │                         │        │        │         │
                ▼         ▼        ▼                         ▼        ▼        ▼         ▼
 components  knowledge   gate   identity                    log      host    actors  trajectory
                │         │        │                         │        │                  │
 stores      knowledge. grants. principals.              log.sqlite  desk.state     trajectories.
             sqlite     sqlite  sqlite                               (host read     sqlite
             (plus bridge mark)                                       model)        (telemetry)

 firebox (external PyPI kernel package) is imported by services and surfaces for plugins, never by components.
```

The two services are independent and do not import each other. `tinderbox.service` covers the knowledge domain (knowledge base, gate, and identity). `tinderbox.runtime` covers protocol execution (the host over a log, role actors, and the dispatcher that invokes them; see [runtime.md](../runtime.md)). The surfaces connect them:

- `tinderbox.tools` exposes read-only knowledge tools to runtime roles in process.
- `tinderbox.rest` serves both services over HTTP: a deployment mounts whichever route plugins it configures, a single `Identity` authenticates callers, and a single `Gate` resolves each caller's role scopes. Operational runtime endpoints require scopes on `runtime.*` nouns; the HTTP layer fetches the caller's scopes from the gate and passes them to `Runtime.operating(scopes)` (`OperatorClient`), which enforces access.
- `tinderbox.bridge` tails the runtime's log and writes configured message facts to `KnowledgeService` through the gate ([bridge.md](../bridge.md)).
- `tinderbox.mcp` exposes external MCP server tools to runtime roles ([mcp.md](../mcp.md)).
- `tinderbox.limits` attaches the `concurrency-limits` plugin (`ConcurrencyLimits`) to enforce per-role and global dispatch caps via the runtime's `Dispatching` waterfall ([limits.md](../limits.md)).

## Plugins

Features outside the minimal core are added through plugins (modeled after Cordis) without modifying core packages.

`firebox` mounts plugins declared in a YAML deployment file (a list of plugin entries with ID-keyed overlays). Each plugin declares the services it `needs` and `provides`, and every resource it registers through `Context` is torn down automatically on unmount ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md)).

- **`firebox` is an external package** with no knowledge of Tinderbox. **No component imports `firebox`:** a component is made mountable by a plugin in a service or surface package, keeping `knowledge`, `gate`, `identity`, `log`, `host`, `actors`, and `trajectory` independent of the kernel.
- **Extensions are external plugins** referenced in the deployment file. An extension requests a service (`KnowledgeService`, `RestApp`, `Runtime`, `Toolsets`) and extends it through that service's public API—adding routes, assigning role actors, registering toolsets, or listening on runtime events.
- **Startup runs in three phases:** all plugins mount in dependency order, `ready` notifications fire once mounting finishes, and background tasks start. Shutdown stops background tasks first, then unmounts plugins in reverse order.

```text
 tinderbox.yml ──▶ firebox ──mounts──▶ knowledge-server ──provides──▶ KnowledgeService, Identity, Gate
                                       rest ──needs Identity, Gate; provides──▶ RestApp
                                       knowledge-routes, runtime-routes, event-routes,
                                         trajectory-routes ──add routers to──▶ RestApp
                                       session, cors ──add cookie auth & CORS to──▶ RestApp
                                       about (deployment plugin) ──adds a route to──▶ RestApp
                                       webserver ──serves──▶ RestApp once all plugins are mounted

                                       sqlite-log ──provides──▶ Log
                                       sqlite-state ──provides──▶ StateStore
                                       runtime ──needs Log, StateStore; provides──▶ Runtime, Toolsets
                                       knowledge-tools, mcp ──register tools in──▶ Toolsets
                                       agent, decision, function ──assign role actors in──▶ Runtime
                                       concurrency-limits ──caps Dispatching events on──▶ Runtime
```

For deployments without a knowledge service, standalone `identity` and `gate` plugins provide `Identity` and `Gate` directly.

## Packages

| Package | Tier | Concern | Port and built-in store | Third-party imports (besides stdlib) |
|---|---|---|---|---|
| `tinderbox.log` | Component | Append-only durable log of JSON entries: append, read from offset, wait | `Log`, `SqliteLog` | None |
| `tinderbox.host` | Component | Per-role enactment records folded from the log via `flint-lang`; log-driven dispatch, retries, and parked turns | Uses `Log` port; `StateStore`, `MemoryState`, `SqliteState` | `flint-lang` |
| `tinderbox.actors` | Component | Protocol role implementations: HTML forms, LLM agent harness, discrete decision actor, Jinja prompts | None | `flint-lang`, Pydantic AI, Jinja2, AG-UI |
| `tinderbox.knowledge` | Component | Ontology-validated entities and relationships, PostgREST query syntax, trigram full-text search | `Store`, `SqliteStore` | Pydantic |
| `tinderbox.gate` | Component | Role-to-scope (`noun:verb`) authorization for loaded protocols and deployment roles | `GrantStore`, `SqliteGrantStore` | `flint-lang` |
| `tinderbox.identity` | Component | Principals, Argon2-hashed keys, role bindings, stateless JWT tokens | `PrincipalStore`, `SqlitePrincipalStore` | PyJWT, `pwdlib` |
| `tinderbox.trajectory` | Component | Per-turn agent activity stored as AG-UI `StoredEvent` records; telemetry only, never read for protocol decisions | `Trajectories`, `SqliteTrajectories` | AG-UI |
| `firebox` | External package (PyPI) | Plugin kernel: dependency-ordered mounting, isolated groups, typed events, live updates, supervision, YAML deployment files | None | Pydantic, PyYAML, Typer |
| `tinderbox.service` | Service | Composes `KnowledgeBase`, `Gate`, and `Identity`; `KnowledgeServer` plugin | None | `flint-lang`, Pydantic, `firebox` |
| `tinderbox.runtime` | Service | Composes `Log`, `Host`, `Actors`, `Gate`, and `Trajectories`; runs protocols, manages `Recorder`, exposes runtime plugins | None | `flint-lang`, Pydantic AI, `firebox` |
| `tinderbox.rest` | Surface | HTTP API over both services: knowledge routes, runtime routes, SSE streams, auth, sessions, CORS, mounted sub-apps | None | FastAPI, Starlette, Pydantic, `flint-lang`, Uvicorn, `firebox` |
| `tinderbox.tools` | Surface | Read-only Pydantic AI knowledge tools (`KnowledgeTools`) and `knowledge-tools` plugin | None | Pydantic AI, `firebox` |
| `tinderbox.mcp` | Surface | Exposes external MCP server tools to runtime roles with turn metadata (`mcp` plugin) | None | Pydantic AI, Pydantic, `fastmcp`, `firebox` |
| `tinderbox.bridge` | Surface | Projects facts from sent log messages into `KnowledgeService` through the gate (`bridge` plugin) | None (stores its cursor mark in the knowledge store) | `flint-lang`, Pydantic, `firebox` |
| `tinderbox.limits` | Surface | Enforces per-role and global concurrency caps on `Dispatching` events (`concurrency-limits` plugin) | None | Pydantic, `firebox` |

The protocol language, engine, and verifier belong to `flint-lang`, which Tinderbox imports as a library and never duplicates.

Package CLI entry points live in `__main__.py` and use Typer (adopted 2026-12-03). Typer is omitted from the table above because only `__main__.py` may import it; library consumers of a package never pull in Typer.

[architecture/primitives.yaml](architecture/primitives.yaml) maps the same system into five primitive groups with their code roots and governing ADRs. Use that map to describe what a change touches; use this document and the package specs under `docs/` for behavioral details.

## Where state lives

All persistent state resides in component-owned stores. Each store is a dedicated file that no other component opens; there are no cross-store joins or multi-store transactions.

| Store | Contents | File marker |
|---|---|---|
| Log (`SqliteLog`) | Immutable entries with sequential offsets | SQLite `application_id` + `FORM` |
| Host state (`SqliteState`) | Per-role, per-enactment rows (record, enabled state, parked turn) plus a watermark (log offset and prior entry digest) | Same |
| Knowledge store (`SqliteStore`) | Entities, property cells, links, trigram index, persisted ontology document, and named marks written atomically with batches | Same |
| Grant store (`SqliteGrantStore`) | Role grants and roles of loaded protocols | Same |
| Principal store (`SqlitePrincipalStore`) | Principals, Argon2 key hashes, and role bindings | Same |
| Trajectories (`SqliteTrajectories`) | Per-turn agent runs and AG-UI `StoredEvent` records. **Telemetry only—not derived from or required by the log** ([ADR 0002](decisions/0002-a-trajectory-is-not-in-the-log.md)) | Same |

A directory-backed knowledge service deployment contains `knowledge.sqlite`, `grants.sqlite`, `principals.sqlite`, and `token.secret` (the JWT signing secret). There is no built-in multi-tenancy inside a store: separate tenants run separate deployments (or isolated mounted plugin groups via `mount`).

**The log is the source of truth; the host's state and the bridge's projections are read models derived from it.** The host updates its state after each log entry, records its offset, and can rebuild the state file from the log if it is deleted; each consumer store keeps its own offset and the log remains unaware of any reader. Any downstream consumer tracks its cursor the same way—for example, the bridge persists its offset as a mark inside the knowledge store in the same transaction as the projected facts. The knowledge base as a whole is not purely derived from the log because operators may also write to it directly. The dispatcher does not wait for the bridge; [ADR 0001](decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md) defines the consistency guarantees.

**Swapping a database** requires writing a new class that implements the component's storage port. Each port's contract rules are parameterized by an empty-store factory so the full rule suite verifies any backend.

## Shared data contracts

Components decouple through shared data shapes rather than cross-component imports.

| Data shape | Owner | Shared between |
|---|---|---|
| Protocol document, record, transaction, outcome, template, sent message | `flint-lang` | Host, actors, and gate (role names) |
| Log entries `host.entry/1` (`FORM`) and `host.turn/1` (`TURN_FORM`) | `tinderbox.host` | Host, log, and log consumers |
| `Turn` (role templates and current record) | Produced by `tinderbox.host` | Dispatcher and actors (each component declares the schema without importing the other) |
| Ontology, entity, link, change, `ParsedQuery` | `tinderbox.knowledge` | Knowledge service and surfaces |
| Scope `noun:verb`, role `Protocol/role` | `tinderbox.gate` | Services; identity treats roles as opaque strings |
| `Claims` (principal, role, expiry) | `tinderbox.identity` | Services and surfaces |

## Primary flows

### Turn execution

```text
 log ──entry──▶ Host: fold into role record ──▶ Dispatcher: message enabled?
                                                    │ yes: pending Turn
                                                    ▼
                                   Actor (function, human, LLM, decision model)
                                                    │ one transaction, or None
                                                    ▼
                    Host: flint-lang engine decides ──accepted──▶ log
```

- **Actors propose; the engine decides.** An actor receives a `Turn` (enabled templates and the role's current record) and produces a transaction or `None`. It has no direct protocol side effects.
- **Dispatch is log-driven.** A log entry updates a role's record; if a message is enabled, the dispatcher invokes that role's actor. The dispatcher may delay or throttle invocation (for example, via `ConcurrencyLimits`), but it never decides whether a role sends.
- **Failure handling.** Transient failures are retried according to `RetryPolicy`; permanent failures or exhausted retries park the turn as a `host.turn/1` entry in the log for operator release.

### Knowledge server request

```text
 HTTP request ──▶ rest: bearer token (or session cookie), Pydantic body
                    │
                    ▼
                 identity.claims(token)  ──▶ Claims (principal, role)
                 service.for_role(role)  ──▶ gate: current Scopes for role
                    │
                    ▼
                 GatedKnowledge: scope permits? ──no──▶ PermissionDeniedError ──▶ rest: HTTP 403
                    │ yes
                    ▼
                 KnowledgeBase ──▶ Store
```

- **In-process agent tools use the same `KnowledgeService` without HTTP.** `KnowledgeTools(service)` is passed to `AgentActor`; each tool call resolves `service.for_role(role)` for the active turn's role ([tools.md](../tools.md)).
- **Scopes are evaluated on every request,** so revoked grants take effect immediately on the next call.
- **Local operators** manage deployment directories directly from the shell without a token via `python -m tinderbox.service`.

## Not yet built

| Item | Current status |
|---|---|
| Pre-send / pre-receive host hook | Needed for transaction signing; open design decision because it could reject messages on receipt. |
| Additional extensions: A2A, AG-UI surface, transaction signing | Scoped as external extensions, not yet built. MCP is built (`mcp` plugin), and AG-UI event schemas are used for trajectories. |
| Kafka log backend; inter-host transport | Planned for Step 7. |
| Direct agent writes to the knowledge base | Intentionally omitted: agent knowledge tools are read-only, a turn's sole state effect is its protocol message, and the bridge projects message facts into the knowledge base. |
| `tb` CLI and `tinderbox.sdk` | Planned HTTP client SDK (`tinderbox.sdk`) with a `tb` operations CLI (`tb serve`, `tb auth login`) over the REST control plane. Not yet built. |
| Built-in human-in-the-loop web UI | Runtime JSON routes, SSE streams, cookie `session`, and `cors` plugins are built; a bundled browser UI is not in core. |
| Row-level / per-principal data access | Deferred due to the complexity of row-level access control and its interaction with relationship traversal. |
| Scopes restricting who may act as a role | Holding a token for a role currently authorizes acting as that role (`RoleClient`); the gate is not checked. Whether acting as a role should require an explicit gate scope remains open. |
| Second backend for any storage port | Not yet implemented; every port is verified by backend-agnostic contract tests. |
