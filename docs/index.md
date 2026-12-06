# Tinderbox

A modular Python runtime stack for running [Agent Interaction Language (`flint-lang`)](https://richardhundt.github.io/flint-lang/) multi-agent protocols in production over [Firebox](https://richardhundt.github.io/firebox/).

Tinderbox turns pure protocol definitions into working applications without heavyweight platform infrastructure—combining a durable append-only log, pluggable human and LLM actors, an ontology-validated knowledge base, role-scoped RBAC, and composable YAML deployments.

<div class="tb-grid">
  <a class="tb-card" href="host/">
    <span class="tb-card__label">Components · 7 Packages</span>
    <span class="tb-card__title">Core Primitives</span>
    <span class="tb-card__body">Durable log, enactment host, human &amp; LLM actors, knowledge base, gate RBAC, Argon2/JWT identity, and AG-UI trajectories.</span>
  </a>
  <a class="tb-card" href="runtime/">
    <span class="tb-card__label">Services &amp; Surfaces</span>
    <span class="tb-card__title">Runtime &amp; HTTP API</span>
    <span class="tb-card__body">Concurrent per-turn dispatch, FastAPI/SSE endpoints, knowledge tools, MCP integration, concurrency limits, and Firebox plugins.</span>
  </a>
  <a class="tb-card" href="founding/">
    <span class="tb-card__label">Design Notes</span>
    <span class="tb-card__title">Founding &amp; Architecture</span>
    <span class="tb-card__body">Three-tier package boundaries, dispatch concurrency, and the Firebox lifecycle studies behind Tinderbox.</span>
  </a>
  <a class="tb-card" href="contributing/">
    <span class="tb-card__label">Contributing</span>
    <span class="tb-card__title">Guide &amp; ADRs</span>
    <span class="tb-card__body">Package architecture, code style, engineering principles, and architecture decision records.</span>
  </a>
</div>

## Quickstart

Requires **Python 3.13+**.

```bash
python3.13 -m venv _venv
_venv/bin/pip install -e ../flint-lang          # protocol engine (local checkout)
_venv/bin/pip install -e '.[test]'
_venv/bin/pip install -e ../firebox --no-deps   # plugin kernel (local checkout)
_venv/bin/python -m pytest
```

### Run a protocol from a durable log

```bash
_venv/bin/python examples/returns-desk/desk.py desk.sqlite --returns 3
```

### Run a standalone knowledge server

```bash
_venv/bin/python -m tinderbox.service create kb --ontology ontology.json
_venv/bin/python -m tinderbox.service grant kb owner '*:*'
_venv/bin/python -m tinderbox.service add kb owner            # prints the API key once
_venv/bin/python -m tinderbox.service bind kb owner owner
_venv/bin/python -m tinderbox.rest kb --port 8765             # Swagger UI at http://127.0.0.1:8765/docs
```

### Run a plugin deployment from YAML

```bash
# Knowledge server with a custom deployment plugin (from examples/knowledge-server/)
python -m firebox plan tinderbox.yml
python -m firebox run tinderbox.yml --strict

# Returns desk with LLM agent + knowledge base (from examples/returns-desk/)
python deployment.py kb --returns 4
python -m firebox run tinderbox.yml --strict --patch local.yml

# Swap the LLM support role for a human over HTTP
python -m firebox run tinderbox.yml --strict --patch person.yml
```

## Architecture

Tinderbox enforces a strict three-tier package hierarchy (verified by [tests/test_components.py](../tests/test_components.py)). Nothing imports upward, and **components** never import each other—they couple only through small, documented data structures.

### Components (standalone, each owns at most one store)

| Package | Responsibility | Reference |
|---|---|---|
| <span class="tb-dot"></span>`tinderbox.log` | Durable append-only log of JSON entries (`Log` port, `SqliteLog`, CLI). | [log.md](log.md) |
| <span class="tb-dot"></span>`tinderbox.host` | Folds log entries through `flint-lang`'s engine into per-role enactment records (`Host`, `StateStore`, `SqliteState`) and schedules single-flight turns (`Dispatcher`, `RetryPolicy`). | [host.md](host.md) |
| <span class="tb-dot"></span>`tinderbox.actors` | Role implementations: HTML `form`/`transaction` for humans, `AgentActor` (LLM work/decide harness), and `DecisionActor` (classification/enum model). | [actors.md](actors.md) |
| <span class="tb-dot"></span>`tinderbox.knowledge` | Ontology-validated entities and links over SQLite with PostgREST filtering and trigram search (`KnowledgeBase`, `Store`, `SqliteStore`). | [knowledge.md](knowledge.md) |
| <span class="tb-dot"></span>`tinderbox.gate` | Role-scoped `noun:verb` permissions (`Gate`, `Scopes`, `GrantStore`, `SqliteGrantStore`). | [gate.md](gate.md) |
| <span class="tb-dot"></span>`tinderbox.identity` | Principals, Argon2 key hashes, role bindings, and stateless JWT tokens (`Identity`, `Tokens`, `PrincipalStore`, `SqlitePrincipalStore`). | [identity.md](identity.md) |
| <span class="tb-dot"></span>`tinderbox.trajectory` | Sidecar store for per-turn AG-UI agent execution traces (`Trajectories`, `SqliteTrajectories`, `StoredEvent`). | [trajectory.md](trajectory.md) |

### Services (compose components; own no store, know no HTTP)

| Package | Responsibility | Reference |
|---|---|---|
| <span class="tb-dot"></span>`tinderbox.service` | Combines `knowledge`, `gate`, and `identity` into `KnowledgeService`, `GatedKnowledge`, and `GatedAdministration`, plus operator CLI commands. | [server.md](server.md) |
| <span class="tb-dot"></span>`tinderbox.runtime` | Combines `log`, `host`, `actors`, `gate`, and `trajectory` into `Runtime`, concurrent per-turn dispatch, `Feed`, `Recorder`, `Toolsets`, `RoleClient`/`OperatorClient`, and Firebox plugins. | [runtime.md](runtime.md) |

### Surfaces (external adapters over services)

| Package | Responsibility | Reference |
|---|---|---|
| <span class="tb-dot"></span>`tinderbox.rest` | FastAPI HTTP/SSE surface over `KnowledgeService` and `Runtime`: OAuth2 bearer auth, browser cookie sessions, CORS, dynamic sub-app mounting (`MountedGroup`), and typed OpenAPI models. | [server.md](server.md) |
| <span class="tb-dot"></span>`tinderbox.tools` | Exposes `KnowledgeService` to `AgentActor` as five read-only Pydantic AI tools (`KnowledgeTools`, `KnowledgeToolsPlugin`), scoped to the active turn's role. | [tools.md](tools.md) |
| <span class="tb-dot"></span>`tinderbox.mcp` | Exposes external MCP server tools to protocol roles (`McpTools`), propagating turn context in MCP `_meta`. Optional extra: `pip install 'tinderbox[mcp]'`. | [mcp.md](mcp.md) |
| <span class="tb-dot"></span>`tinderbox.limits` | Global and per-role concurrency caps via `Dispatching` middleware (`ConcurrencyLimits` / `concurrency-limits` plugin). | [limits.md](limits.md) |
| <span class="tb-dot"></span>`tinderbox.bridge` | Tails the host log and projects sent-message parameters into `KnowledgeService` as entities and links (`Bridge`, `GatedBridge`, `BridgePlugin`). | [bridge.md](bridge.md) |

## Scope boundaries

- **No monolithic control plane:** Each deployment is a self-contained directory of SQLite files. Multi-tenancy is composed via isolated Firebox plugin groups (`MountedGroup` + `isolate: true`), never tenant columns.
- **Engine lives upstream:** Protocol parsing, verification, and decision semantics live in [flint-lang](https://richardhundt.github.io/flint-lang/) and are consumed purely as a library.
- **Kernel lives upstream:** Plugin lifecycle, dependency resolution, live reloading, supervision, and YAML patching live in [Firebox](https://richardhundt.github.io/firebox/).

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](../LICENSE) for the full text.
