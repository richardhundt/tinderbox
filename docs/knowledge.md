# Knowledge base

Reads and writes typed entities and relationships against a persisted `Ontology`, without projecting the ontology into DDL or a table-per-type schema.

## Scope

The knowledge base provides a focused interface for storing and querying ontology-typed entities and relationships without projecting the ontology into DDL or per-type tables. It is agnostic to where the system's source of truth lives and has no event log, no journal, and no version history. It has no awareness of principals, roles, protocols, or HTTP, and its storage layer is cleanly replaceable without affecting the log or grant stores. Authorization, syncing from the host log, and history belong to separate components; `tinderbox.service` places the gate in front of it ([server.md](server.md)).

```python
ontology = Ontology.model_validate({...})                         # platform ontology shape
knowledge = KnowledgeBase.create(SqliteStore.create("knowledge.sqlite"), ontology)
knowledge = KnowledgeBase(SqliteStore.open("knowledge.sqlite"))   # later: loads the stored ontology

await knowledge.put("Order", {"order_id": "O-1", "price": "89.90"})
await knowledge.link(Ref(type="Order", id="O-1"), "placed_by", Ref(type="Customer", id="C-7"))
await knowledge.find("Order", parse_query_params({"price": "gt.50", "order": "price.desc"}))
await knowledge.neighbours(Ref(type="Order", id="O-1"), "placed_by")
await knowledge.search("mueler", min_score=0.5)                   # returns list[SearchHit]
```

## Data model

**Entities, attributes, and links.** The data model uses an entity/attribute table paired with a dedicated link table rather than a generic triple store or attributes alone.

| Concept | Definition | Primary key |
|---|---|---|
| Entity | An ontology entity type paired with a stringified identity | `(type, id)` |
| Attribute | A single property value on an entity; writing it again replaces the prior value | `(type, id, name)` |
| Link | A directed relationship between two entities; an entity may have many | `(source_type, source_id, type, target_type, target_id)`, indexed from both ends |

- **Entity types are stored in a column, and references are `(type, id)` pairs (`Ref`).** Nothing is parsed out of a combined string.
- **Multi-valued scalar sets** have no dedicated table: store them either as a `json` list written whole, or as small linked entities.

## Ontology

`Ontology` follows the platform's ontology shape (its `docs/ontology-shape.md`). Each `EntityType` exposes its `identity` property and `EntityType.get_property(name)` for property lookup.

```json
{"entity_types": [{"label": "Order",
                   "properties": [{"name": "order_id", "identity": true},
                                  {"name": "price", "type": "decimal", "required": true},
                                  {"name": "tier", "type": "Tier"}]}],
 "relationships": [{"type": "placed_by", "source": "Order", "target": "Customer"}],
 "enumerations": {"Tier": [{"value": "gold", "description": "Spends a lot."}, {"value": "plain"}]}}
```

| Property type | Canonical value | Comparison key |
|---|---|---|
| `string` (default) | Text | Text |
| `integer`, `float` | Number (`float` must be finite) | Number |
| `decimal` | Exact decimal string (`"89.90"`), preserving every digit | Number (`float`) |
| `boolean` | `true` or `false` | Number (`1.0` / `0.0`) |
| `date` | ISO-8601 date string (`"2026-12-02"`) | Text |
| `datetime` | Timezone-aware ISO-8601 string, normalized to UTC with microsecond precision | Text (orders chronologically) |
| Enumeration name | One of the enumeration's declared string values | Text |
| `json` | Any JSON value | Not comparable |

An entity's `id` is the stringified value of the single property marked `identity` on its `EntityType`.

| Rule | Guarantee |
|---|---|
| ONT-1 | `Ontology` matches the platform ontology shape and rejects unknown fields (`extra="forbid"`) rather than silently dropping them. |
| ONT-2 | Each `EntityType` declares exactly one `identity` property of type `string` or `integer`. Every property type is a built-in scalar or a declared enumeration, and both endpoints of every relationship are declared entity types. |
| ONT-3 | Every property value normalizes into a `Cell` holding its canonical JSON value and its comparison key (`text` or `number`, or neither for `json`). |
| ONT-4 | Passing a value that does not match its property type raises `SchemaViolationError`. |
| ONT-5 | `KnowledgeBase(store)` loads the ontology persisted in `store`. Opening a store with no ontology raises `NoOntologyError`; `KnowledgeBase.create(store, ontology)` initializes it once. |
| ONT-6 | `replace(ontology)` installs a new ontology and re-indexes every affected entity so comparisons and trigram search reflect the new property types. |
| ONT-7 | If existing entities or links violate the replacement ontology (removed entity type or property, incompatible property type, changed identity, or links using a removed relationship), `replace` raises `OntologyMigrationError` listing every violation in `.misfits` and modifies nothing. |

**The ontology persists inside the store.** Previously, callers passed the ontology every time they constructed a `KnowledgeBase`, leaving nothing to verify that a store matched the schema it was written under. Now `KnowledgeBase(store)` opens the store with no schema argument, and `replace(ontology)` is the only way to migrate it.

## Entities and links

| Rule | Guarantee |
|---|---|
| KB-1 | `put` stores an entity and `get` returns it with every property value in canonical form. Requesting a missing entity raises `NotFoundError`. |
| KB-2 | `put` replaces all properties of an entity. `patch` updates selected properties, unsetting any property whose value is `None`. An entity's identity cannot be changed by `patch`. |
| KB-3 | Any write that violates the ontology (unknown entity type, unknown property, missing required property, or invalid value type) raises `SchemaViolationError` and writes nothing. |
| KB-4 | `link` connects two existing entities along a relationship permitted between their types by the ontology. Adding an existing link is idempotent, and `unlink` on an absent link is a no-op. |
| KB-5 | `neighbours` returns entities one link away of a given relationship type, outgoing by default or incoming when `incoming=True`. |
| KB-6 | Deleting an entity removes all of its incoming and outgoing links. |
| KB-7 | A batch passed to `apply(changes)` commits atomically—all changes succeed or none are written—and each change validates against the intermediate state produced by earlier changes in the same batch. |
| KB-8 | An entity's `id` is the stringified value of its `identity` property. |
| KB-9 | Entities and links persisted in a store survive closing and reopening the store. |
| KB-10 | `Merge` upserts an entity: if absent, it creates the entity (requiring all required properties of its type); if present, it merges incoming properties onto the existing ones. It must include the identity property, validates against the ontology, sees earlier changes in the same batch, and is idempotent. |
| KB-11 | `apply(changes, mark=(name, document))` persists an opaque JSON document under `name` in the same transaction as the batch; if the batch fails, no mark is written. `mark(name)` returns the document unchanged, and the knowledge base never inspects its contents. |

## Queries in PostgREST syntax

Because no off-the-shelf Python library parses PostgREST filter syntax server-side, Tinderbox adapts the existing parser from `flint-platform` (`flint.graph.query`).

```
price=gt.100&status=in.(open,held)&or=(paid.is.false,placed_on.lt.2026-10-01)&order=placed_on.desc&limit=10&select=price,note
```

| Layer | Responsibility |
|---|---|
| `query.py` | Parses PostgREST query parameters into a `ParsedQuery` via `parse_query_params`. Ported from `flint.graph.query` (lines 62–388), with `select=*` added and double-quoted values added on 2026-12-03 (FIND-9). |
| `selection.py` | Validates and compiles a `ParsedQuery` against an `Ontology` via `compile_query(ontology, type, parsed)`, producing a backend-agnostic `Selection`. |
| `Store` | Translates a `Selection` into backend-specific queries (SQL for `SqliteStore`). |

| Rule | Guarantee |
|---|---|
| FIND-1 | With no query (`query=None`), `find` returns at most 50 entities of the requested type, ordered by `id`. |
| FIND-2 | Comparisons follow the property's ontology type: decimals compare numerically, and datetimes compare as UTC instants regardless of input offset. |
| FIND-3 | Supports `in`, case-sensitive `like`, case-insensitive `ilike`, and `is.null`; `*` is the wildcard for `like` and `ilike`. |
| FIND-4 | A negated condition (`not.*`) matches only entities that have the property set to a different value, not entities where the property is unset. |
| FIND-5 | Top-level conditions combine with logical AND; `or`, `and`, `not.or`, and `not.and` form logical groups that can nest. |
| FIND-6 | Supports `order` with `asc`, `desc`, `nullsfirst`, and `nullslast`; `limit` between 1 and 100 with `offset >= 0`; and `select` to project a subset of properties. |
| FIND-7 | `compile_query` raises `QueryValidationError` for queries incompatible with the ontology or unsupported here: unknown entity types or properties, mistyped values, pattern matching on numeric properties, comparisons on `json` properties, `fts` filters, aggregates, or field aliases. |
| FIND-8 | Malformed PostgREST query syntax raises `QueryParseError`. |
| FIND-9 | Double-quoted values are parsed verbatim inside `in.(...)` lists and logical groups, where commas or parentheses would otherwise act as delimiters: `note=in.("shoes, size 44",Laces)`, `or=(note.eq."shoes, size 44",price.lt.10)`. Inside quotes, `\"` unescapes to `"` and `\\` to `\`. Outside lists and groups, no delimiter splitting occurs and quotes remain literal. An unclosed quote raises `QueryParseError`. |

## Trigram search

Fuzzy search uses lightweight, language-agnostic trigram matching with no stemming.

> `search(text, *, type=None, limit=20, min_score=0.5)` returns `list[SearchHit]`. An entity matches if at least one of its `string` properties contains at least the fraction `min_score` of the query's trigrams; `SearchHit.score` is that fraction. Before extracting trigrams, both indexed property values and search queries are folded: diacritics are stripped (NFKD) and text is case-folded. (On the HTTP `/search` route, `min_score` is exposed as the query parameter `?least=`.)

An exact substring match scores `1.0`, while a query with typos matches with a lower score. `KnowledgeBase.score` computes scores outside the store using one uniform rule, so result ranking is identical across all `Store` implementations.

| Rule | Guarantee |
|---|---|
| SEARCH-1 | Any exact substring of a `string` property matches its entity with `score == 1.0`. |
| SEARCH-2 | Case and diacritics are ignored: `muller` matches `"Müller"`. |
| SEARCH-3 | Queries with typos match entities sharing enough trigrams, ranked highest score first, bounded by `min_score` (HTTP `?least=`) and `limit`. |
| SEARCH-4 | `search` can be restricted to one entity `type`. It indexes `string` properties only; filter enumerations, numbers, and dates with `find`. |
| SEARCH-5 | A query that folds to fewer than three characters raises `ValueError`. |
| SEARCH-6 | The search index updates immediately on every write. Subclasses can override `fold` to customize normalization consistently for both indexing and querying. |

## Persistence (`Store` and `SqliteStore`)

`Store` is a `typing.Protocol` port, parallel to the log store. It persists entities, pre-validated `Cell` attributes, links, the ontology document, and opaque marks. `KnowledgeBase` validates writes into `SetEntity`, `DropEntity`, `AddLink`, and `DropLink` operations and compiles reads into `Selection` plans before calling the store.

`SqliteStore` is the built-in SQLite backend. Regardless of the ontology, it uses a fixed schema of six tables: `entities`, `attributes`, `links`, an FTS5 virtual table `search` using the trigram tokenizer, a single-row `ontology` table, and a `marks` table. Each row in `attributes` stores the canonical JSON value alongside typed `text` and `number` comparison columns. Other database backends can implement the same `Store` protocol with their own storage layout.

**Each store owns its database file exclusively.** Giving each store its own database file enforces clean storage isolation: no other component opens the file, joins against its tables, or shares transactions with it.

`tests/knowledge/store_rules.py` defines the contract suite that every `Store` implementation must pass; `tests/knowledge/test_sqlite_store.py` runs it against `SqliteStore`.

| Rule | Guarantee |
|---|---|
| STORE-1 | An entity is stored as its set of `Cell` attributes, and `SetEntity` replaces them atomically. An entity with zero attributes can still exist. |
| STORE-2 | `apply` commits a sequence of writes atomically: all writes succeed or none take effect. |
| STORE-3 | `entities(selection)` compares text values as text and numeric values as numbers, supporting `null` checks, negation, ordering, `limit`, and `offset`. |
| STORE-4 | `links` queries relationships from either endpoint, and `DropEntity` deletes all links attached to that entity. |
| STORE-5 | `candidates` returns indexed property texts containing at least one trigram from the query. |
| STORE-6 | Reopening a store preserves all written data. `SqliteStore.open` raises `InvalidStoreError` if the file is not a valid SQLite knowledge store matching `APPLICATION_ID` and schema version `FORM` (3). |
| STORE-7 | `SqliteStore` creates only its fixed tables (`entities`, `attributes`, `links`, `marks`, `ontology`, and the FTS5 table `search`)—never per-entity-type tables. |
| STORE-8 | Passing an invalid write object to `apply` raises `TypeError` and rolls back all preceding writes in the batch. |
| STORE-9 | `ontology()` returns the persisted ontology JSON verbatim. `set_ontology(document, writes)` commits the ontology and migration writes atomically. `refs()` lists every entity reference in the store. |
| STORE-10 | `mark(name)` returns the JSON document stored under `name` verbatim. Marks commit atomically with `apply`; an `apply` call without a mark leaves existing marks untouched, and distinct mark names are independent. |

## HTTP surface

Not part of this package. An earlier standalone HTTP app with an unconfigured `view` hook was removed because an unauthenticated HTTP layer is insecure. The HTTP routes now live in `tinderbox.rest` behind bearer-token authentication, governed by rules REST-1 through REST-8 ([server.md](server.md)). `Knowledge` remains here as a `typing.Protocol` matching `KnowledgeBase`, implemented by `GatedKnowledge` in `tinderbox.service`.

## Design choices

| Choice | Rationale and trade-off |
|---|---|
| Every entity type has exactly one `identity` property, whose stringified value is the entity's `id`. | Entities are keyed by a domain attribute already defined in the ontology rather than a second synthetic key. Trade-off: an entity type with no natural key must declare a dedicated ID property. |
| Platform ontology fields unused here (`pole_type`, `unique`, `cardinality`, `kinds`, `imports`, `extensions`) are rejected. | Mirrors the platform's strict validation because silently ignoring unknown fields caused bugs there. Trade-off: platform ontology files using those fields cannot be loaded unmodified. |
| `put` replaces, `patch` updates selectively, and `apply` executes a batch as a single store write. | Groups of entity and link mutations commit atomically. |
| Marks are opaque JSON documents stored alongside data. | External writers such as the bridge can persist their source cursor in the same transaction as the entities they write, keeping cursor and data consistent without teaching the knowledge base about logs or sources of truth. Trade-off: one extra table holding non-knowledge metadata. |
| `Merge` is a dedicated mutation alongside `Put` and `Patch` (added 2026-12-03). | Without `Merge`, an upsert writer would have to read before writing, breaking single-batch atomicity. Trade-off: three entity-writing mutation types instead of two. |
| Decimals are compared via IEEE 754 `float` in the `number` column. | Keeps a single numeric comparison column for all numeric types. Trade-off: decimals differing only beyond ~15 significant digits compare equal, though the stored JSON string preserves all digits. |
| Search text folding runs in `KnowledgeBase` before data reaches the store. | Enforces identical normalization across all `Store` backends; SQLite's FTS5 tokenizer only extracts trigrams. |
| `search` evaluates at most 1,000 candidate property texts (`CANDIDATES = 1000`). | Scoring happens in Python outside the index. Trade-off: for queries composed of very common trigrams, matching entities ranked past the 1,000th FTS5 candidate are missed. |
| `Store` methods are synchronous; `KnowledgeBase` offloads each call to a worker thread via `asyncio.to_thread`. | Matches the host log's pattern: individual store operations are short. |
| `replace` validates every entity of a changed type against the new ontology and rewrites those entities and the ontology document in one `set_ontology` transaction. | Guarantees stored comparison keys and search text always match the active ontology. Trade-off: migrating a changed type reads and rewrites every entity of that type. |
| `refit` skips entities whose `EntityType` definition is unchanged when `enumerations` are also unchanged. | Most schema migrations are additive and touch no existing entities. |

## Known limits

- **No built-in access control.** Any caller with a direct reference to a `KnowledgeBase` can read and write all data. `tinderbox.service` enforces scopes via `GatedKnowledge` ([server.md](server.md)); row-level own-data access is parked.
- **No concurrency guard between `replace` and writes.** A write validated against the old ontology while `replace` is running could commit after the migration. Deployments must serialize schema replacements against concurrent writers.
- **No property renames in `replace`.** A renamed property appears as a removed property under the new ontology and fails migration. Type changes succeed only if every existing value is already valid under the new type (for example, `integer` to `decimal` succeeds; arbitrary `string` to `integer` fails).
- **No version history.** Overwriting a property discards the previous value. Maintaining history is left to outer layers.
- **Single-hop traversal and no aggregates or aliases.** Queries cannot traverse multi-hop paths, compute aggregates, or alias projected properties.
- **ASCII-only `ilike` in SQLite.** SQLite's `LIKE` folds ASCII case only. Trigram `search` folds full Unicode.
- **PostgREST syntax is read-only.** Filtered writes, `Prefer` headers, and range pagination are not implemented.
- **Single backend implemented.** The `Store` contract suite tests `SqliteStore`; no second database backend has been tested against it yet.
