# Knowledge tools for agents

Read-only knowledge base tools for the agent harness (`tinderbox.tools`). An agent queries the knowledge base through the gate scopes granted to the active turn's role.

## Purpose

`tinderbox.tools` connects the agent harness (`AgentActor`, which accepts Pydantic AI toolsets) to `KnowledgeService`, giving agents scoped, read-only knowledge access.

```python
service = KnowledgeService.open("kb")
support = AgentActor(refund, model, toolsets=[KnowledgeTools(service)])
```

| Tool | Arguments | Return value |
|---|---|---|
| `knowledge_types` | None | Entity types the role may read, along with their properties, relationships whose source and target are both readable, and enumerations used by those types. Tool instructions direct the model to call this first. |
| `knowledge_get` | `type`, `id` | Single entity identified by type and ID. |
| `knowledge_find` | `type`; optional `query` (mapping of PostgREST conditions plus `order`, `limit`, `offset`, and `select`). Omitting `query` returns the first entities sorted by ID up to the toolset's configured `limit` (default `20`). | Matching entities of one type. |
| `knowledge_search` | `text`; optional `type` to restrict to one entity type; `limit` (default `10`). | Matching entities found by trigram/fuzzy text search (tolerates substrings and typos), each paired with a `score`. |
| `knowledge_neighbours` | `type`, `id`, `relationship` (required), `incoming` (default `False`). | Entities one link away: outgoing targets by default, or incoming sources when `incoming=True`. |

Relationships are directed from source to target, and `incoming` selects which direction to traverse. For a `placed_by` relationship from `Order` to `Customer`:

```python
knowledge_neighbours(type="Order", id="O-9", relationship="placed_by")                      # customer of the order
knowledge_neighbours(type="Customer", id="C-1", relationship="placed_by", incoming=True)    # orders of the customer
```

| Tool | Result shape |
|---|---|
| `knowledge_get` | Entity dict: `{"type": "Customer", "id": "C-1", "properties": {"customer_id": "C-1", "name": "Ada"}}`. Unset properties are omitted. |
| `knowledge_find`, `knowledge_neighbours` | List of entity dicts in the same format. |
| `knowledge_search` | List of `{"entity": {...}, "score": 0.6}`, where `score` is the fraction of the query text's trigrams present in a text property (`1.0` for an exact substring match). |
| `knowledge_types` | `{"types": [...], "relationships": [...], "enumerations": {...}}`, formatted as in the ontology and filtered to what the role may read. |

Pydantic AI exposes each tool's parameter schema to the model automatically. The tables above serve prompt authors specifying relationship names and test authors scripting `FunctionModel` stubs.

In a deployment file, attach the tools via the `knowledge-tools` plugin:

```yaml
- id: knowledge-tools
  name: knowledge-tools
  config:
    roles: [Refund/support]        # protocol-qualified roles that receive the toolset
```

The plugin offers the toolset to each listed role, and the runtime constructs each role's agent with those toolsets ([runtime.md](runtime.md)). The agent's own plugin entry does not list tools.

**Every knowledge tool is strictly read-only.** Agents mutate the knowledge base only by sending protocol messages through the log, which the bridge then projects into the knowledge base. This preserves the harness's two-stage invariant: during Work the model reads the knowledge base, and during Decide its output is constrained to a single protocol message validated by the engine.

**This read-only rule applies to the knowledge base, not to all external tools.** The two-phase turn guards write-model/read-model separation between the protocol and the knowledge base; it does not preclude tools with side effects outside that context. Tools acting outside the knowledge base—such as workspace file edits or shell commands—are provided by MCP servers, which enforce their own sandboxing ([mcp.md](mcp.md)).

## Architecture: an in-process surface

`tinderbox.tools` is the second surface over `KnowledgeService` (the first is HTTP). It gives in-process agents access to the service without making authorization decisions of its own: the gate and `KnowledgeService` enforce all permissions.

| Call step | Component |
|---|---|
| Resolve caller role | `KnowledgeTools.role(ctx)` reads `Protocol/role` from `ctx.deps` (`TurnContext`). |
| Resolve current role scopes | `KnowledgeTools.scoped_knowledge(ctx)` calls `KnowledgeService.for_role()`, which queries the gate on every call and returns a `GatedKnowledge` view. |
| Execute the read | `GatedKnowledge` checks scopes and delegates to `KnowledgeBase`. |
| Translate errors for the model | `KnowledgeTools.run_read()` returns the result or raises `ToolFailed` / `ModelRetry`. |

A single `KnowledgeTools` instance can be shared across every turn and every role in a deployment. Subclasses can override `role`, `scoped_knowledge`, or `run_read`.

## Plugin configuration

The `knowledge-tools` entry point maps to `tinderbox.tools:KnowledgeToolsPlugin` with configuration model `KnowledgeToolsConfig`. It declares `needs = (KnowledgeService, Toolsets)`, bridging the two services without either importing the other.

| Field | Description |
|---|---|
| `roles` | Required list of protocol-qualified role names (`Protocol/role`) that receive the toolset. |
| `prefix` | Prefix prepended to tool names (default `"knowledge_"`). |
| `descriptions` | Optional mapping overriding entries in `DESCRIPTIONS` (`types`, `get`, `find`, `search`, `neighbours`). |
| `limit` | Default maximum number of entities returned by `knowledge_find` when the model omits a limit (default `20`). |

Every configured role must exist in both the runtime and the gate. `Toolsets.offer` rejects unknown runtime roles; `KnowledgeToolsPlugin.mount` then calls `service.scopes(role)` for each role so any role missing from the gate fails startup immediately with `RoleRemovedError`. Load protocol definitions into the gate before starting the deployment: `python -m tinderbox.service load DIR document.json`.

A role registered in the gate with zero grants still mounts successfully and receives the toolset; every read call returns a permission denial to the model until grants are added.

## Error handling for the model

`KnowledgeTools.run_read` translates service and query exceptions into Pydantic AI tool responses:

| Condition | Model-visible error | Mechanism |
|---|---|---|
| Missing scope (`PermissionDeniedError`) or removed role (`RoleRemovedError`) | Non-retryable tool failure carrying the service reason (e.g. `no scope lets a caller read Ticket: it takes Ticket:read`). | Pydantic AI `ToolFailed` |
| Missing entity (`NotFoundError`) | Non-retryable tool failure (e.g. `there is no Order 'O-9'`). | Pydantic AI `ToolFailed` |
| Invalid PostgREST query syntax, unknown property, or search text shorter than three characters (`ValueError`) | Error description prompting the model to fix its arguments and call again. | Pydantic AI `ModelRetry` |

## Rules

| Rule | Guarantee |
|---|---|
| TOOL-1 | There are five tools (`knowledge_types`, `knowledge_get`, `knowledge_find`, `knowledge_search`, `knowledge_neighbours`), and all five are strictly read-only: calling every tool leaves the knowledge base unchanged. Every tool exposes a description for itself and each of its arguments. |
| TOOL-2 | Each tool returns the knowledge base data accurately: single entity lookup, filtered/ordered lists, scoped or global text search, and outgoing or incoming neighbours. When `knowledge_find` receives no explicit limit, it returns at most the toolset's configured `limit`. |
| TOOL-3 | Every call executes under the active turn role's current gate scopes via `KnowledgeService.for_role()`. One `KnowledgeTools` instance serves multiple roles with their respective scopes; revoking a grant takes effect on the very next call; a removed role receives `RoleRemovedError` as a tool failure. |
| TOOL-4 | `PermissionDeniedError`, `RoleRemovedError`, and `NotFoundError` are surfaced to the model as `ToolFailed`. Malformed or invalid queries (`ValueError`) raise `ModelRetry` with the reason. Querying a non-existent entity type is denied identically to an unauthorized type. |
| TOOL-5 | `knowledge_types` returns only entity types the role may read, relationships whose source and target types are both readable, and enumerations referenced by at least one readable type. |
| TOOL-6 | Deployments customize tool names and descriptions via `prefix=` and `descriptions=`. Passing a description key for a non-existent tool raises `ValueError`. |
| TOOL-7 | Subclasses can override `KnowledgeTools.role` to control which role identity a call executes as. |
| TOOL-8 | Inside `AgentActor`, the model reads with `KnowledgeTools` during Work, receives tool failures when denied, and then runs Decide with the same tools listed and closed by `ClosedToolset`. |
| TOOL-9 | `KnowledgeToolsPlugin` offers one `KnowledgeTools` instance backed by the deployment's `KnowledgeService` and entry configuration to each configured role (and no others) until unmounted. An unknown runtime role, an unregistered gate role (`RoleRemovedError`), or an unknown description key fails plugin mount (and halts startup under `--strict`). |
| TOOL-10 | The example deployment `examples/returns-desk/tinderbox.yml` runs the returns desk to completion with a test model at `support`: the agent inspects readable types and shop policy through the offered tools, receives permission failures for unreadable types, decides, and exits cleanly once every return finishes. |

## Manual model run

Tested manually on 2026-12-03 against a local model endpoint (no automated test calls it). `examples/returns-desk/agent_desk.py --knowledge DIR` populates a knowledge base with orders and the shop's return policy, grants `Refund/support` read scopes for both, and equips the agent with `KnowledgeTools` instead of the custom Python tool functions:

| Metric | Result |
|---|---|
| Returns | 4 of 4 completed; process exited with code 0 |
| Tool calls | 25 total: `knowledge_types` (7), `knowledge_get` (14), `knowledge_find` (3), `knowledge_search` (1) |
| First action | Called `knowledge_types`, then fetched the `returns` policy and the relevant order by ID |
| Order over 200.00 | Escalated to finance using the order price read from the knowledge base |

This single run shows that the default tool descriptions were sufficient for that model to discover the schema and retrieve the needed entities, without measuring consistency across models or runs.

## Design choices

| Choice | Rationale and trade-off |
|---|---|
| Dedicated surface package `tinderbox.tools`. | Bridges `TurnContext`, `KnowledgeService`, and Pydantic AI without coupling `tinderbox.knowledge` to agents or `tinderbox.actors` to the knowledge base. |
| Role identity is read from `TurnContext` on every call. | Allows one shared toolset across all roles and prevents the model from choosing its own caller role. Trade-off: `tinderbox.tools` depends on `TurnContext`'s shape. |
| Scopes are queried from the gate on every call rather than cached per turn. | Revoked grants take effect immediately. Trade-off: one gate store read per tool call. |
| Denials and missing entities return `ToolFailed` instead of aborting the turn. | Lets the model continue with the data it is allowed to read instead of failing a turn whenever an agent explores available types. |
| `ToolFailed` for permanent failures; `ModelRetry` for fixable query errors. | Matches Pydantic AI's distinction so non-retryable permission or lookup errors do not consume model retry budgets. |
| PostgREST query syntax as a string-to-string dict for `knowledge_find`. | Reuses the knowledge base's existing query parser and a syntax LLMs already recognize; the tool description documents supported operators. |
| Tool-level descriptions are overridden via `descriptions=`; argument descriptions come from method docstrings. | Covers the most common deployment customization directly. Trade-off: changing argument text requires subclassing `KnowledgeTools`. |
| Default `knowledge_find` limit of 20 entities. | Avoids flooding model context windows when the model omits a limit. |
| No standalone link-listing tool. | `knowledge_neighbours` directly answers the entity-centric traversal questions agents ask. |
| Roles are configured on `knowledge-tools`, not on each agent entry. | Tools register via `runtime.Toolsets`, keeping tool plugins independent of specific actor plugins. Trade-off: inspecting an agent's tools requires reading the tool plugin entries. |
| Plugin checks each role's scopes via `KnowledgeService` during `mount`. | Catches missing gate registrations at startup using the service's own `RoleRemovedError` while keeping authorization logic inside the service. |

## Known limits

- **Type-level scoping only (no row-level isolation).** A role granted read access to an entity type can read every entity of that type (e.g. every order, not just the order for the current return). Row-level scoping is deferred.
- **Reads are not recorded as provenance outside the conversation.** What an agent read appears in its trajectory/conversation history, not in a dedicated audit link to the resulting log entry.
- **Gate registration is checked only at mount time.** If a role is removed from the gate later, the plugin stays mounted and subsequent tool calls fail with `RoleRemovedError`.
- **No role widening or narrowing per call.** Tools expose no argument for overriding the turn's role.
- **Verified manually on only one model.**
