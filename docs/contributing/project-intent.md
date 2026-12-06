# Project intent

What Tinderbox is for, what belongs in its core, what belongs in extensions, and how to evaluate new proposals.

## The intent

Tinderbox is a minimal, extensible runtime stack for hosting Agent Interaction Language protocols in real-world applications. Its core covers two-phase propose-dispose execution, an agent loop, human-in-the-loop participation, tools, access control, decision models, and knowledge management for agents. Features outside the core are added through plugins (following the Cordis plugin model), including extensions such as A2A, MCP, AG-UI, and transaction signing.

Three terms anchor the design:

| Term | Requirement |
|---|---|
| **Minimal** | The core includes only what is required to host protocols usefully and remains small enough for one developer to hold in mind. |
| **Extensible** | Features outside the core can be added easily as external plugins without modifying core source code. |
| **Useful** | Built for real applications rather than engine demos: models constrained to protocol-valid messages, humans in the loop, tools, access control, and agent-accessible knowledge. |

The hosted artifact is fixed: protocols written in Agent Interaction Language, compiled to `flint-lang` protocol documents, and evaluated by `flint-lang`'s engine. Tinderbox is the runtime stack around that engine.

## Core capabilities

Core capabilities and their current status:

| Capability | Implementation in Tinderbox | Status |
|---|---|---|
| Protocol hosting | `Host` reconstructs each role's per-enactment record by folding a durable append-only log through the `flint-lang` engine. Dispatch is driven by the log. | Built: [log](../log.md), [host](../host.md) |
| Two-phase propose-dispose | Actors propose a single message; the engine decides whether to accept it. In `AgentActor`, the LLM first gathers context using read-only knowledge tools and then outputs one engine-valid message. This invariant protects the knowledge base (writes come only from protocol messages via the bridge) while still permitting external-effect tools via MCP servers ([tools](../tools.md)). | Built: [actors](../actors.md) |
| Agent loop | Pydantic AI-based `AgentActor` with usage limits, retry policies, and parked turns escalated to operators when a turn cannot proceed. | Built |
| Human in the loop | Humans participate as protocol roles: with a role-scoped token over HTTP, a client lists pending turns and submits a filled template; the engine's decision becomes the HTTP response. Operators release parked turns at runtime. HTML forms (`form`, `transaction`) are generated from the same templates. | Built: [runtime](../runtime.md). Cookie sessions (`session`) and `cors` are built; no bundled web UI page yet. |
| Tools | `AgentActor` accepts Pydantic AI toolsets. `KnowledgeTools` provides five read-only tools over `KnowledgeService`, authorized against the active turn's role scopes. | Built: [tools](../tools.md). Mounted via `knowledge-tools` to attach toolsets to configured roles. |
| Plugins | The `firebox` kernel mounts plugins from a YAML deployment file in dependency order (`needs`/`provides`). | Built: [kernel](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md). Mounts both the knowledge server and the protocol runtime with its actors ([runtime](../runtime.md)). |
| Access control | Protocol-scoped role grants (`Gate`), principals with hashed keys and JWTs (`Identity`), and scope-enforced knowledge/admin facades (`GatedKnowledge`, `GatedAdministration`). | Built for the knowledge base and runtime operations: [gate](../gate.md), [identity](../identity.md), [server](../server.md). For acting as a role (`RoleClient`), holding a token for that role authorizes participation without checking additional scopes. |
| Decision models | `DecisionActor` uses a Pydantic AI `DecisionModel` to select the message and its discrete enum/boolean values in a single request. | Built |
| Agent knowledge management | Ontology-validated entities and relationships with PostgREST queries and trigram search, exposed behind role scopes via tools and REST. Sent message facts are projected from the host log by the bridge. | Built: [knowledge](../knowledge.md), [server](../server.md), [tools](../tools.md), [bridge](../bridge.md). Agents mutate the knowledge base only indirectly through protocol messages. |
| Operational resilience | Configurable `RetryPolicy`, parked turns for operator intervention, and per-role/global concurrency caps (`concurrency-limits`). | Built: [host](../host.md), [limits](../limits.md) |

## Extensions outside the core

Features outside the core are built as plugins rather than added to core packages.

**Target extensions:** A2A, MCP, AG-UI, transaction signing, and similar integrations. MCP is implemented as the `mcp` plugin ([mcp](../mcp.md)), and AG-UI event schemas back the `trajectory` plugin ([trajectory](../trajectory.md)). A2A, a dedicated AG-UI surface, and transaction signing are not yet built. Each is an extension rather than part of the core. (The founding note originally listed A2A and AG-UI under "What is left out"; they remain out of core and are now categorized as plugin extensions.)

**Reference model (Cordis):** Cordis is the plugin framework powering DeepSeek's agent harness. Its kernel mounts and unmounts plugins according to service dependencies and automatically cleans up everything a plugin registers on unmount, allowing model adapters, tools, storage, agent loops, and UIs to be composed as plugins.

**Tinderbox's kernel and extension seams:** `firebox` ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md)) provides dependency-ordered plugin mounting, YAML deployment files, isolated plugin groups, typed `Told`/`Around` events, and automatic teardown on unmount. It mounts both the knowledge server and the protocol runtime ([runtime](../runtime.md)). Plugins extend the core through these seams:

| Seam | Extension capability |
|---|---|
| Actors (`Actor` callable or `RoleActor` plugin subclass) | Custom role implementations |
| `Toolsets` | Additional tools for agent roles (for example, the `mcp` plugin) |
| Storage ports (`Log`, `Store`, `GrantStore`, `PrincipalStore`, `StateStore`, `Trajectories`) | Alternative database backends |
| Surfaces over `KnowledgeService` or `Runtime` | Alternative transports beyond HTTP |
| Runtime events (`Dispatching`, `DispatchFinished`, `ModelRequesting`, `ToolCalling`, `TurnParked`, `AgentEvent`) | Concurrency caps (`concurrency-limits`), telemetry (`trajectory`), and custom interception |
| Jinja `Prompts` templates and injected collaborators (policy, clock, hasher) | Behavioral customization without editing source |
| Log entry `envelope` (persisted opaquely by `Host`) | Metadata such as transaction signatures alongside messages |

**Remaining gap:** `Host` does not yet provide a pre-send or pre-receive hook, which transaction signing requires. Plugins can currently add HTTP routes, register agent tools, bind role actors, record telemetry, and wrap dispatches, but cannot yet intercept or reject inter-host messages at the host boundary.

## Out of core scope

These boundaries apply to the core; extensions may still introduce these capabilities when needed.

| Excluded from core | Rationale |
|---|---|
| Broad platform machinery: control plane, shared database across components, Studio | Avoids tight coupling and kitchen-sink platform complexity in the core runtime. |
| Built-in multi-tenancy | Not a core requirement for a minimal stack; separate tenants use separate deployments or isolated plugin groups. |
| General-purpose RBAC | Built-in access control is scoped specifically to loaded protocols; deployments needing general-purpose RBAC can integrate an external system such as Keycloak. |
| Bi-temporal data model | Simple timestamps are sufficient for the core knowledge store. |
| Per-type DDL tables | Entities and relationships are stored in fixed tables without projecting the ontology into per-type DDL schemas. |
| Duplicate protocol rules | `flint-lang` is the sole authority on valid messages; neither Tinderbox nor the knowledge base re-evaluates protocol rules. |
| Global consensus or central enactment coordinator | `flint-lang` requires neither. |

## What keeps the stack minimal and extensible

The architecture enforces this intent directly ([engineering-principles.md](engineering-principles.md)):

- **Single-concern pieces with no cross-piece imports:** loosely coupled packages with a clear separation of concerns.
- **Storage behind ports:** each storage layer is independently replaceable without affecting other pieces.
- **Transport-agnostic services behind thin surfaces.**
- **Familiar libraries:** built on standard Python tooling (FastAPI, Pydantic, Pydantic AI) rather than custom wrappers.
- **Deployment-level customization without source edits.**

## Evaluating proposals

Evaluate every new feature proposal in this order:

1. **Is it necessary to host protocols usefully?** If so, it is a core candidate—compare it against the "Core capabilities" table above.
2. **Does an existing primitive already cover it?** Check [primitives.yaml](architecture/primitives.yaml). If an existing primitive covers the need, reject the proposal and record the decision in [decisions/](decisions/index.md) naming that primitive.
3. **Can it live outside the core as an extension?** External protocols (A2A, MCP, AG-UI), message signing, alternative transports, and additional storage backends belong in extensions. Add only the minimal seam to the core, not the extension itself.
4. **Does it trigger a tripwire?** Check the tripwires in [PRINCIPLES.md](../../PRINCIPLES.md). If any triggers, resolve the architectural question with maintainers before building.

## Open questions

- **Pre-send / pre-receive host hook:** needed for transaction signing and message verification at the host boundary.
- **Stronger knowledge-base consistency:** the bridge is built and the dispatcher does not wait for it ([ADR 0001](decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md)); the optional wait-for-offset mechanism is documented there but not implemented.
- **Role-level submission scopes:** currently a token for a role authorizes acting as that role (`RoleClient`), while operational endpoints check runtime scopes (`OperatorClient`); whether acting as a role should require an explicit gate scope remains open.
- **Row-level access to a caller's own data:** deferred because row-level access control introduces significant complexity around relationship traversal.
- **Inter-host transport and Kafka log backend.**
- **Project license and repository hosting.**
