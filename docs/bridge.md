# The bridge

The bridge (`tinderbox.bridge`) tails the host's log and projects facts from sent protocol messages into the knowledge base, making protocol outcomes readable by agents.

## Purpose

Without the bridge, the knowledge base contains only data written directly by operators. A role's local record shows only what that role sent and received in a single enactment; nothing lets an agent query the outcome of another return for the same order. With the bridge configured:

```yaml
- id: bridge
  name: bridge
  config:
    as: bridge                        # role identity used to write through the gate
    facts:
      Refund:                         # protocol name
        RequestReturn:                # message name
          - entity: Return
            id: returnId              # entity identity from a message parameter
            set: {item: item, reason: reason}
          - link: of_order
            from: {Return: returnId}
            to: {Order: orderId}
        Approve:
          - {entity: Return, id: returnId, set: {decision: decision, label: label}}
        Refunded:
          - {entity: Return, id: returnId, set: {settlement: settlement}}
```

After a return is approved and refunded, the knowledge base contains:

```json
{"type": "Return", "id": "R-1",
 "properties": {"return_id": "R-1", "item": "Trail Runner shoes, size 44", "reason": "A full size too small",
                "decision": "approved", "label": "DHL-RET-R-1", "settlement": "refunded"}}
```

along with an `of_order` link from `Return` `R-1` to `Order` `O-1`. Agents read these entities and links through the knowledge tools under their role's scopes ([tools.md](tools.md)).

## Declaring message facts

Message-to-fact mappings are declared in the deployment file, keyed by protocol and message name (`Facts.from_mapping`). Keeping fact mappings in the deployment leaves charter protocols untouched and keeps the ontology deployment-specific.

| Fact type | Model | Behavior |
|---|---|---|
| `entity`, `id`, `set` | `EntityFact` | Creates the entity with the given type and identity if it does not exist, and merges each property in `set` from the named message parameter without erasing other existing properties. |
| `link`, `from`, `to` | `LinkFact` | Adds a directed link of type `link` between two existing entities, each specified as `{EntityType: parameter_name}`. Both endpoints must exist. |

**Fact values come strictly from message parameters, never literal constants.** A Charter protocol binds each message parameter at most once per enactment. Because every projected property value comes from a bound parameter, re-applying an entry or applying entries out of order produces the exact same knowledge base state. Literal constants (such as `status: approved`) are disallowed because two messages setting the same property to different constants would depend on application order.

**Startup validation (`Facts.validate`):** before the bridge runs, `Bridge.check()` calls `Facts.validate(protocols, ontology)` and raises `InvalidFactsError` if any declaration is invalid: an unknown protocol or message, a parameter not bound by the message (e.g. `NIL`-adorned), an unknown entity type or property, an identity property duplicated inside `set`, or a relationship that does not connect the declared source and target entity types.

**Programmatic customization:** `Facts.for_message(protocol, message)` looks up the declared facts for a message, and `Bridge.changes(entry, ontology)` converts a log entry into `Change` operations (`Merge` and `Join`). A deployment needing derived values (such as combining two parameters) can subclass `Bridge`, override `changes`, and return custom `Change` objects; the knowledge base still validates every write against the ontology.

## Log consumption and marks

| Aspect | Behavior |
|---|---|
| Eligible entries | Only entries recording a **sent** message (`form == FORM` and `kind == SENT`) for a configured protocol (including draining versions of that protocol name, learned from `runtime.all_protocols()` and `host.protocol/1` entries) produce facts. Receipt entries, protocol definition entries, parked/released turn entries, and unconfigured protocols/messages are skipped so each message produces its facts once. |
| Parameter lookup | Parameters are collected from the message's `keys`, `in`, and `out` mappings. |
| Atomic commit | Each entry's changes and the updated cursor mark are committed in a single knowledge-base transaction (`KnowledgeBase.apply(..., mark=...)`). |
| No-op entries | Entries that produce no facts advance the cursor in memory and flush on the next write or at the end of the batch. |
| Graceful shutdown | When `stop()` is called, `run()` drains every entry currently in the log before exiting so a stopping deployment leaves all sent messages projected. |

**Cursor persistence (the mark).** The bridge persists its position as a JSON document in the knowledge base under a configured mark name (default `"host-log"`), committed atomically alongside each entry's facts:

```json
{"offset": 9336, "digest": "…", "set_aside": [{"offset": 412, "error": "NotFoundError", "why": "there is no Order 'O-9'"}]}
```

On startup, the bridge loads its mark and verifies that `digest` matches the canonical SHA-256 digest of the log entry at `offset - 1`. Each store keeps its own offset: the knowledge store persists the mark as opaque JSON with no awareness of logs or offsets ([knowledge.md](knowledge.md)), and the log knows nothing about the bridge. If the log ends before `offset` or has a different entry at `offset - 1`, startup raises `MarkMismatchError` and refuses to run.

## Handling rejected entries

Entries that fail to apply are set aside rather than halting the stream.

| Aspect | Behavior |
|---|---|
| Set-aside errors (`NOT_APPLIED`) | Non-fatal knowledge-base rejections: `SchemaViolationError` (and other `ValueError`s), `NotFoundError` (and other `LookupError`s, such as linking to a missing entity), and `PermissionDeniedError` / `RoleRemovedError` (`PermissionError`). |
| Recording a failure | The bridge records `SetAside(offset, error_class_name, message)` in the mark, advances past the entry, and invokes `Bridge.on_set_aside(entry, error)` (which logs an `ERROR` line by default: `NOT APPLIED the entry at offset 412 (NotFoundError: there is no Order 'O-9'): it is set aside, and tried again at the next start`). |
| Subsequent entries | Processing continues normally. Later facts targeting an entity that failed to be created may also be set aside until the earlier entry succeeds. |
| Retries | Set-aside entries are retried earliest-first on every startup and whenever `Bridge.retry()` is called. Entries that succeed are removed from `set_aside`. Operators can trigger retries via `OperatorClient.retry` or `POST /consumers/{name}/retry`. |
| Fatal errors | Any exception outside `NOT_APPLIED` (such as a storage I/O failure) terminates `run()`. Under Firebox, the plugin enters the `failed` state, stopping the deployment under `--strict` or a supervisor with `give_up: stop`. |

## Consistency model

**The dispatcher does not wait for the bridge.** Both tail the host log independently without coordinating. Consequently, an agent can be dispatched before the bridge has projected the facts of the log entry that triggered its turn. The agent's own role record is always up to date; only cross-role or cross-enactment facts in the knowledge base may lag. A lagging projection never alters which messages a role is legally permitted to send, though it can influence which message an agent chooses.

See ADR [0001](contributing/decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md) for the full decision record and the stronger-consistency options deferred.

## Gate authorization (`GatedBridge`)

When mounted as a plugin, `BridgePlugin` constructs a `GatedBridge` that writes through `KnowledgeService.for_role(role)` as the role configured under `as` (default `"bridge"`). This role does not need to belong to any protocol. Operators grant the scopes required by its declared facts and mark:

```bash
python -m tinderbox.service grant kb bridge Return:write     # create/merge Return entities
python -m tinderbox.service grant kb bridge Order:read       # link Return entities to Order targets
python -m tinderbox.service grant kb bridge knowledge.marks:read
python -m tinderbox.service grant kb bridge knowledge.marks:write      # persist cursor mark
```

During `BridgePlugin.mount`, `GatedBridge.check()` validates both the fact mappings (`InvalidFactsError`) and every required scope (`PermissionDeniedError`): `knowledge.marks:read`, `knowledge.marks:write`, `write` on every mutated entity type (and link source type), and `read` on every link target type. Any missing scope fails plugin mount (and halts startup under `--strict`; see [plugins.md](plugins.md), "A wrong deployment"). During `run()`, `GatedBridge.get_knowledge()` re-fetches scopes from `KnowledgeService.for_role()` on each batch, so revoking a grant takes effect on the next batch and causes rejected writes to be set aside.

`knowledge.marks` is a service-owned noun (like `gate.grants`). Entity-type wildcards such as `*:write` never match owned nouns, so a principal granted write access to all entity types cannot alter a bridge's cursor mark.

## Classes and plugin API

```python
class Bridge:
    def __init__(self, log, knowledge, protocols, facts, *, name="host-log", idle=0.5, batch=100)
    async def get_knowledge(self) -> Knowledge             # hook: Knowledge handle for the current batch
    def changes(self, entry, ontology) -> list[Change]     # hook: map one log entry to KB changes
    def on_set_aside(self, entry, error) -> None           # hook: called when an entry is set aside
    async def check(self) -> None                          # validate facts (and scopes in GatedBridge)
    async def run(self) -> None                            # tail from persisted mark until stop()
    def stop(self) -> None                                 # drain tail and exit run()
    async def position(self) -> Position                   # persisted offset, digest, and set_aside
    async def retry(self) -> list[int]                     # retry set-aside entries; return applied offsets
    async def rewind(self, offset=0) -> None               # reset cursor to offset and replay from there
```

| Plugin | Class | Needs | Provides | Config fields (`BridgeConfig`) |
|---|---|---|---|---|
| `bridge` | `tinderbox.bridge:BridgePlugin` | `Log`, `Runtime`, `KnowledgeService` | `Bridge` | `as` (`role`), `facts`, `mark` |

`GatedBridge(log, service, role, protocols, facts, **more)` subclasses `Bridge` to resolve a role-scoped `GatedKnowledge` view per batch via `get_knowledge()` and verify required scopes in `check()`. `BridgePlugin.bridge(log, service, protocols)` can be overridden in subclasses to return a custom `Bridge` or `GatedBridge` subclass.

**Rewinding.** Calling `rewind(offset)` repositions the bridge to `offset` (verifying `0 <= offset <= log.end()`) so every entry from `offset` onward is re-applied. Use this after updating a deployment's fact mappings: a restarted bridge otherwise resumes from its existing mark and leaves prior entries untouched.

**Multiple bridges.** Two bridges writing to the same knowledge base maintain independent cursors by configuring distinct `mark` names.

**Operator visibility.** `BridgePlugin` attaches the bridge to `Runtime` as a log consumer under its plugin entry ID until unmounted. Operators inspect progress and set-aside entries and trigger retries or rewinds programmatically via `OperatorClient.consumers()`, `OperatorClient.retry()`, and `OperatorClient.rewind()`, or over HTTP via `GET /consumers`, `POST /consumers/{name}/retry`, and `POST /consumers/{name}/rewind` ([runtime.md](runtime.md), "The consumers of the log").

Like `tinderbox.tools`, `tinderbox.bridge` is a **surface** connecting the runtime log and `KnowledgeService` without owning policy: the deployment declares which facts to project, and `KnowledgeService` enforces schema and authorization.

## Supporting additions to `tinderbox.knowledge`

| Addition | Description |
|---|---|
| Marks | `KnowledgeBase.apply(changes, mark=(name, document))` stores a JSON document atomically with a batch of changes, and `KnowledgeBase.mark(name)` retrieves it. Backed by a dedicated SQLite table (file format version 3; version 2 files are rejected and must be recreated). |
| `Merge` change | `Merge(type, properties)` (`{"op": "merge"}`) creates an entity if absent and merges the specified properties without overwriting unrelated properties—unlike `Put` (full replacement) or `Patch` (requires existing entity). Supported in HTTP batch endpoints as well. |

## Rules

| Rule | Guarantee |
|---|---|
| FACT-1 | A fact is either an `EntityFact` (`entity`, `id`, `set`) or a `LinkFact` (`link`, `from`, `to`). Messages without declared facts produce no changes. Malformed fact entries—neither kind, extra keys, or endpoints naming other than one entity—are rejected during parsing (`Facts.from_mapping`). |
| FACT-2 | `Facts.validate` raises `InvalidFactsError` for any fact referencing an unknown protocol, message, or parameter; an unbound (`NIL`) parameter; an unknown ontology entity type, property, or relationship; or an entity's identity property repeated inside `set`. |
| BRIDGE-1 | Every sent message's declared facts appear in the knowledge base with the exact values bound by that message, links connect the expected entities, and the bridge finishes at the log end with the last entry's digest and no set-aside entries. |
| BRIDGE-2 | Each message produces facts once from its `SENT` entry. Receipt entries, parked/released turn entries, messages without declared facts, and entries from unconfigured protocols produce no facts and are skipped. |
| BRIDGE-3 | Re-applying entries or applying them out of order—including replaying the entire log or applying entries in reverse order—produces the identical knowledge base state. |
| BRIDGE-4 | An entry that raises a `NOT_APPLIED` error (`SchemaViolationError`, `NotFoundError`, `PermissionDeniedError`, etc.) is recorded in `set_aside` with its offset and reason, reported via `on_set_aside`, and skipped so later entries proceed. Set-aside entries are retried earliest-first on startup and on `retry()`, leaving the list once applied. |
| BRIDGE-5 | On restart, the bridge resumes from its persisted mark without re-reading entries earlier than `offset - 1`. Facts and mark updates are atomic: a write failure at any point leaves exactly the facts preceding the persisted mark, and restarting reaches the same final state. |
| BRIDGE-6 | A mark whose offset exceeds the log end or whose preceding entry digest does not match raises `MarkMismatchError` at startup. `rewind` validates that the target offset lies within the log. |
| BRIDGE-7 | `rewind(offset)` replays entries from `offset` onward (applying updated fact mappings), retains set-aside entries strictly before `offset`, drops set-aside entries at or after `offset`, and repositions a running bridge safely. |
| BRIDGE-8 | Subclasses can override `changes` and `on_set_aside`. Multiple bridges maintain independent marks. Calling `stop()` drains remaining log entries before `run()` exits. Invalid facts are rejected before `run()` processes any entries. |
| BRIDGE-9 | `BridgePlugin` writes through the gate as its configured `as` role (`GatedBridge`). Revoking a grant takes effect on the next batch and sets aside failing entries with the service's `PermissionDeniedError`; restoring the grant and retrying applies them. Restarting resumes from the mark. The bridge is registered as a runtime log consumer under its plugin entry ID until unmounted. |
| BRIDGE-10 | Missing required scopes (`PermissionDeniedError`), invalid facts (`InvalidFactsError`), or a missing `KnowledgeService` prevent `BridgePlugin` from mounting (halting startup under `--strict`). Entity-type wildcards (`*`) do not match `knowledge.marks`. |

See [knowledge.md](knowledge.md) (STORE-10, KB-10, KB-11) for mark and merge rules, [server.md](server.md) (VIEW-9) for mark scopes, and [tools.md](tools.md) (TOOL-10) for the end-to-end returns-desk deployment using the bridge.

## Design choices

| Choice | Rationale and trade-off |
|---|---|
| **Message parameters only, no literal constants.** | Guarantees idempotent and order-independent projection for retries and replays. Trade-off: deployments cannot write synthetic status strings; callers infer state from which properties are populated (or use a `Bridge` subclass where ordering matters). |
| **Dedicated `Merge` operation for `EntityFact`.** | Avoids read-modify-write races between checking existence and updating properties, keeping each entry atomic. Trade-off: adds one change type to `tinderbox.knowledge`. |
| **Writes under its own dedicated role (`as`).** | Preserves the single-gate model without granting write scopes to protocol actor roles. |
| **`knowledge.marks` is an owned noun excluded from `*`.** | Cursor state is operational metadata rather than domain knowledge, so broad entity write scopes cannot corrupt bridge offsets. |
| **Entire entry is set aside on failure, not individual facts.** | Each log entry commits in one atomic transaction. Trade-off: a missing link target blocks the same entry's entity creation and can cascade to subsequent updates on that entity until retried. |
| **Additive facts only (no deletes).** | Mirrors the append-only host log; operators correct erroneous facts directly. |
| **Mapping changes apply only via explicit `rewind`.** | Replay is safe, and letting operators decide when to re-project avoids unexpected full-log scans on restart. Trade-off: requires reading from the rewind offset and has no standalone CLI subcommand yet. |
| **Graceful shutdown drains the log tail first.** | Ensures a cleanly stopped deployment has projected every sent message. Trade-off: a large backlog can exceed the kernel's shutdown grace period and be cancelled, with remaining entries applied on next startup. |
| **Implemented as a surface package.** | Connects `tinderbox.runtime` and `tinderbox.service` without allowing services to import one another. |

## Known limits

- **Eventual consistency with agent dispatch.** An agent can execute before the bridge projects the triggering log entry (see "Consistency model" and ADR 0001).
- **Pull-based visibility for set-aside entries.** Failures are logged once via `on_set_aside` and queried on demand through `OperatorClient.consumers()` / `GET /consumers`. No offline CLI inspects or retries a stopped deployment's bridge; restarting retries automatically.
- **Projects locally sent messages only.** Messages received from remote hosts have no local `SENT` entry (cross-host transport is not yet built).
- **One-to-one parameter mapping in YAML.** Combining or transforming parameters requires a `Bridge` subclass overriding `changes`.
- **Knowledge base is not purely log-derived.** Because operators also write directly to the knowledge base, it cannot simply be dropped and rebuilt from the log; only bridge-projected facts can be replayed via `rewind`.
- **SQLite store format version 3 required.** Pre-bridge version 2 knowledge bases are rejected and must be recreated with `python -m tinderbox.service create`.
