# Tinderbox

[![Docs](https://img.shields.io/badge/docs-GitHub%20Pages-d97706?logo=materialformkdocs&logoColor=white)](https://richardhundt.github.io/tinderbox/)
[![PyPI](https://img.shields.io/pypi/v/tinderbox-runtime?logo=pypi&logoColor=white)](https://pypi.org/project/tinderbox-runtime/)
[![Tests](https://github.com/richardhundt/tinderbox/actions/workflows/tests.yml/badge.svg)](https://github.com/richardhundt/tinderbox/actions/workflows/tests.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-16a34a)](LICENSE)

A modular Python runtime stack for running [charter](https://github.com/richardhundt/charter) multi-agent protocols in production.

Tinderbox turns pure `charter` protocol definitions into working applications without heavyweight platform infrastructure:

- **Durable log-driven execution:** An append-only SQLite log (Kafka-ready via a minimal port) is the single source of truth; per-role enactment state is projected beside it and rebuilds from the log on crash or restart.
- **Pluggable actors for any role:** Drive protocol roles with Python functions, HTML forms for humans, LLM agents (Pydantic AI two-stage work/decide loop with constrained JSON Schema output), or `/v1/systemone` decision models.
- **Scoped knowledge & auth:** A fixed-schema, ontology-validated knowledge base with PostgREST query syntax and trigram search, protected by role-scoped RBAC (`Gate`), Argon2/JWT authentication (`Identity`), and a FastAPI HTTP/SSE surface.
- **Composable YAML deployments:** Assemble only the components you need via [Firebox](https://github.com/richardhundt/firebox) plugins, with hot-reloaded config patches, MCP tool servers, concurrency caps, and AG-UI trajectory recording.

## Quickstart

Requires **Python 3.13+**.

```bash
pip install tinderbox-runtime
# Or with MCP server support:
pip install 'tinderbox-runtime[mcp]'
```

For local development and running the test suite:

```bash
python3.13 -m venv .venv
.venv/bin/pip install -e '.[test]'
.venv/bin/python -m pytest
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

Tinderbox enforces a strict three-tier package hierarchy (verified by [tests/test_components.py](tests/test_components.py)). Nothing imports upward, and **components** never import each other—they couple only through small, documented data structures.

### Components (standalone, each owns at most one store)

| Package | Responsibility |
|---|---|
| `tinderbox.log` | Durable append-only log of JSON entries (`Log` port, `SqliteLog`, CLI). |
| `tinderbox.host` | Folds log entries through `charter`'s engine into per-role enactment records (`Host`, `StateStore`, `SqliteState`) and reactively schedules single-flight turns per `TurnKey` (`Dispatcher`, `RetryPolicy`). |
| `tinderbox.actors` | Role implementations: HTML `form`/`transaction` for humans, `AgentActor` (LLM work/decide harness), and `DecisionActor` (classification/enum model), both on Pydantic AI. |
| `tinderbox.knowledge` | Ontology-validated entities and links over a fixed SQLite schema with PostgREST filtering and trigram search (`KnowledgeBase`, `Store`, `SqliteStore`). |
| `tinderbox.gate` | Role-scoped `noun:verb` permissions (`Gate`, `Scopes`, `GrantStore`, `SqliteGrantStore`). |
| `tinderbox.identity` | Principals, Argon2 key hashes, role bindings, and stateless JWT tokens (`Identity`, `Tokens`, `PrincipalStore`, `SqlitePrincipalStore`). |
| `tinderbox.trajectory` | Sidecar store for per-turn AG-UI agent execution traces (`Trajectories`, `SqliteTrajectories`, `StoredEvent`). |

### Services (compose components; own no store, know no HTTP)

| Package | Responsibility |
|---|---|
| `tinderbox.service` | Combines `knowledge`, `gate`, and `identity` into `KnowledgeService`, `GatedKnowledge`, and `GatedAdministration`, plus operator CLI commands. |
| `tinderbox.runtime` | Combines `log`, `host`, `actors`, `gate`, and `trajectory` into `Runtime`, concurrent per-turn dispatch, `Feed`, `Recorder`, `Toolsets`, `RoleClient`/`OperatorClient`, and Firebox plugins. |

### Surfaces (external adapters over services)

| Package | Responsibility |
|---|---|
| `tinderbox.rest` | FastAPI HTTP/SSE surface over `KnowledgeService` and `Runtime`: OAuth2 bearer auth, browser cookie sessions, CORS, dynamic sub-app mounting (`MountedGroup`), and typed OpenAPI `*Response` models. |
| `tinderbox.tools` | Exposes `KnowledgeService` to `AgentActor` as five read-only Pydantic AI tools (`KnowledgeTools`, `KnowledgeToolsPlugin`), scoped to the active turn's role. |
| `tinderbox.mcp` | Exposes external MCP server tools to protocol roles (`McpTools`), propagating turn context in MCP `_meta`. Optional extra: `pip install 'tinderbox-runtime[mcp]'`. |
| `tinderbox.limits` | Global and per-role concurrency caps via `Dispatching` middleware (`ConcurrencyLimits` / `concurrency-limits` plugin with `max_concurrent` and `roles`). |
| `tinderbox.bridge` | Tails the host log and projects sent-message parameters into `KnowledgeService` as entities and links (`Bridge`, `GatedBridge`, `BridgePlugin`), tracking its offset atomically via a knowledge mark. |

## Scope boundaries

- **No monolithic control plane:** Each deployment is a self-contained directory of SQLite files. Multi-tenancy is composed via isolated Firebox plugin groups (`MountedGroup` + `isolate: true`), never tenant columns.
- **Engine lives upstream:** Protocol parsing, verification, and decision semantics live in `charter` and are consumed purely as a library.
- **Kernel lives upstream:** Plugin lifecycle, dependency resolution, live reloading, supervision, and YAML patching live in [Firebox](https://github.com/richardhundt/firebox).

## Documentation & Layout

| Area | Paths |
|---|---|
| Contributor guide & ADRs | [docs/contributing/index.md](docs/contributing/index.md), [docs/contributing/architecture.md](docs/contributing/architecture.md), [docs/contributing/code-style.md](docs/contributing/code-style.md), [docs/contributing/decisions/](docs/contributing/decisions/index.md), [PRINCIPLES.md](PRINCIPLES.md) |
| Component references | [log](docs/log.md), [host](docs/host.md), [actors](docs/actors.md), [knowledge](docs/knowledge.md), [gate](docs/gate.md), [identity](docs/identity.md), [trajectory](docs/trajectory.md) |
| Service & surface references | [runtime](docs/runtime.md), [server](docs/server.md), [plugins](docs/plugins.md), [tools](docs/tools.md), [mcp](docs/mcp.md), [bridge](docs/bridge.md), [limits](docs/limits.md) |
| Design notes | [founding](docs/founding.md), [dispatch-concurrency](docs/dispatch-concurrency.md), `docs/firebox-*.md` |
| Examples & reference app | `examples/returns-desk/`, `examples/knowledge-server/`, `examples/triage/`, [Kindling](https://github.com/richardhundt/kindling) |
| Tests | `tests/` (mirroring `src/tinderbox/` plus `tests/test_components.py` and `tests/test_primitives.py`) |

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) for the full text.
