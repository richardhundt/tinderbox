# The knowledge base

Given an ontology, it reads and writes entities and their relationships. That is all it knows.

**Status, 2026-12-02:** built on Richard's word ("bring the parser over and build the knowledge base"). The gate that stands in front of it is a piece of its own, built the same day ([gate.md](gate.md)). Richard has not reviewed the rules.

## Its scope, in Richard's words

- "given an ontology, let me read and write entities and their relationships without having to project the ontology into DDL statements and a fixed table-per-type schema. That's really all it should know."
- On where the truth of a deployment lives: "it's a source of truth question. I don't think the knowledge base should know or care though. That's a broader system design question. I'd imagine the knowledge base should just have an interface for putting data in and getting it out."
- On the stores of the log, the access rules and the knowledge base: "each storage layer should be cleanly replaceable by a different store without interfering with the other two."

So it has no log, no journal and no history. It knows no principal, no role and no protocol. A gate, a bridge from the host's log, and whatever keeps a history are other pieces, put around it by the deployment.

```python
ontology = Ontology.model_validate({...})                 # the platform's shape
knowledge = KnowledgeBase(ontology, SqliteStore.create("knowledge.sqlite"))

await knowledge.put("Order", {"order_id": "O-1", "price": "89.90"})
await knowledge.link(Ref(type="Order", id="O-1"), "placed_by", Ref(type="Customer", id="C-7"))
await knowledge.find("Order", parse_query_params({"price": "gt.50", "order": "price.desc"}))
await knowledge.neighbours(Ref(type="Order", id="O-1"), "placed_by")
await knowledge.search("mueler")
```

## The model

**Decided with Richard, 2026-12-02: entities, attributes and links.** Not triples, and not attributes alone. He asked whether an attribute table with a link table would do; Claude's verdict was that it is the better of the two for this project, and he agreed.

| Thing | What it is | Its key |
|---|---|---|
| An entity | A type of the ontology and an identity | `(type, id)` |
| An attribute | One value of one property of an entity. Setting it again replaces it. | `(type, id, name)` |
| A link | A relationship from one entity to another. An entity can have many. | The whole link, read from either end |

- **A type is a column, and a reference is a pair.** Nothing is parsed out of a string.
- **A set of plain values** has no home of its own: it is a `json` list written whole, or entities of a small type with links to them. Richard agreed to that price.

## The ontology

The shape is the platform's (its `docs/ontology-shape.md`).

```json
{"entity_types": [{"label": "Order",
                   "properties": [{"name": "order_id", "identity": true},
                                  {"name": "price", "type": "decimal", "required": true},
                                  {"name": "tier", "type": "Tier"}]}],
 "relationships": [{"type": "placed_by", "source": "Order", "target": "Customer"}],
 "enumerations": {"Tier": [{"value": "gold", "description": "Spends a lot."}, {"value": "plain"}]}}
```

| Type of a property | A value | It is compared as |
|---|---|---|
| `string` (the default) | Text | Text |
| `integer`, `float` | A number | A number |
| `decimal` | Text with its digits, `"89.90"`; no digit is lost | A number |
| `boolean` | `true` or `false` | A number |
| `date` | `"2026-12-02"` | Text |
| `datetime` | Text with an offset; kept in UTC with six digits of a second | Text, which then orders as time |
| The name of an enumeration | One of its values | Text |
| `json` | Any JSON value | Not compared |

The identity of an entity is the value of the one property that its type marks `identity`, as text.

| Rule | |
|---|---|
| ONT-1 | The ontology has the shape of the platform's, and a member that is not known is refused, not dropped. |
| ONT-2 | An entity type names exactly one property as its identity, a string or an integer. Each type of a property is one that there is, and each end of a relationship is an entity type. |
| ONT-3 | A value has the normal form of its type, and the text or the number that it is compared by. |
| ONT-4 | A value that is not of its type is `Unfit`. |

## Entities and links

| Rule | |
|---|---|
| KB-1 | An entity is put and got, with each value in its normal form. One that is not there is `NotFound`. |
| KB-2 | `put` replaces each property; `patch` sets some, and `None` unsets one. The identity does not change. |
| KB-3 | A write that does not fit the ontology is `Unfit`, and nothing is written: a property that the type has not, a required property left out, a value of another type. |
| KB-4 | A link joins two entities that are there, by a relationship of the ontology between their types. The same link again is one link; to remove one that is not there is no error. |
| KB-5 | The neighbours of an entity are one link away, in either direction. |
| KB-6 | An entity that is deleted takes its links with it. |
| KB-7 | A batch (`apply`) is made whole or not at all, and each change sees the ones before it. |
| KB-8 | The identity of an entity is the value of its identity property as text. |
| KB-9 | What a knowledge base has is there when its store is opened again. |

## Lists, in PostgREST's syntax

**Decided by Richard, 2026-12-02:** "If there's an off-the-shelf PostgREST library we can use, wouldn't that make more sense instead of inventing our own?" One search found no Python library that parses that syntax on a server. The platform has such a parser, and he said: "bring the parser over".

```
price=gt.100&status=in.(open,held)&or=(paid.is.false,placed_on.lt.2026-10-01)&order=placed_on.desc&limit=10&select=price,note
```

| Layer | What it does |
|---|---|
| `query.py` | The platform's parser (`flint.graph.query`, lines 62 to 388), as it was, with `select=*` added. Query parameters in, a `ParsedQuery` out. |
| `selection.py` | What a parsed query means for an ontology: each field is a property of the type, and each value a value of that property's type. A `Selection` out, which names no database. |
| The store | Turns a selection into its own SQL. |

| Rule | |
|---|---|
| FIND-1 | With no query, the entities of a type come by their id, fifty at most. |
| FIND-2 | A value is compared as its type says: a decimal as a number, a datetime as an instant whatever offset it is written with. |
| FIND-3 | `in`, `like` (which tells capitals from small letters), `ilike` and `is.null`; `*` stands for any text. |
| FIND-4 | A negated condition holds for an entity that has the property with another value, not for one without it. |
| FIND-5 | Conditions are joined by "and"; `or`, `and` and `not` make groups, which nest. |
| FIND-6 | `order` with `asc`, `desc`, `nullsfirst` and `nullslast`; `limit` from 1 to 100, and `offset`; `select` gives some properties. |
| FIND-7 | A query that the ontology does not bear is refused: a property that the type has not, a value of another type, a pattern asked of a number, a `json` property compared, an aggregate, an alias. |
| FIND-8 | A query that is not in the syntax is a parse error. |

## The search

**Decided with Richard, 2026-12-02:** by trigrams. He asked for something for fuzzy matching, "only if cheap", with no stemming "or anything language specific".

> An entity is found when one of its `string` properties has at least the share `least` of the trigrams of the query. The score is that share. Before either is cut into trigrams, a text is folded: no marks on its letters, and no difference between capitals and small letters.

A whole match has the score 1, so a part of a text is found exactly; a text with a mistake in it is found with a lower score. The score is counted outside the store, in one way for every store, so the order of what is found is the same everywhere.

| Rule | |
|---|---|
| SEARCH-1 | A part of a text finds its entity with the score 1. |
| SEARCH-2 | Capitals and marks on letters make no difference: `muller` finds "Müller". |
| SEARCH-3 | A text with a mistake finds what shares enough of its trigrams, the best first; `least` and `limit` bound it. |
| SEARCH-4 | A search can be of one type. It reads `string` properties only: an enumeration, a number and a date are found by a list. |
| SEARCH-5 | A search of fewer than three characters is an error. |
| SEARCH-6 | The search follows each write. A subclass folds as its language does, for what is indexed and for what is asked. |

## The store

`Store` is a port, as the log has one. It keeps entities, cells and links, and it knows no ontology: a write comes with each cell made, and a read with a selection.

`SqliteStore` is the first. It has three tables whatever the ontology says, `entities`, `attributes` and `links`, and an FTS5 index with the trigram tokenizer. An attribute has its value as JSON, and beside it a `text` column and a `number` column: what it is compared by, in a column of that type. Another database can lay the same out in its own way.

**The file is the store's alone** (Richard, of one file for each store: "That's good hygiene. It'll keep us honest."). No other piece opens it, no table of it is joined with another piece's, and nothing commits together with it.

`tests/knowledge/store_rules.py` has the rules that every store is held to; `test_sqlite_store.py` runs them for SQLite.

| Rule | |
|---|---|
| STORE-1 | An entity is its cells, and a set replaces them. An entity with no cell is there. |
| STORE-2 | A batch is made whole or not at all. |
| STORE-3 | A selection compares text as text and numbers as numbers, with `null`, negation, order, limit and offset. |
| STORE-4 | Links are read from either end, and go with their entity. |
| STORE-5 | The candidates of a search are the texts that have one of its trigrams. |
| STORE-6 | A store that is opened again has what was written. A file that is no store is refused. |
| STORE-7 | The SQLite store has its three tables and the index, and no table for an entity type. |
| STORE-8 | What is no write is refused, and the writes before it are not made. |

## Over HTTP

```python
app = create_app(view)        # tinderbox.knowledge.api, on FastAPI
```

`view` is the deployment's: a request in, the knowledge that this caller gets out. It is where one caller is told from another and where a gate is put in front. There is no default, and this module knows neither a gate nor a principal. `Knowledge` is a `typing.Protocol` with the methods of `KnowledgeBase`; what stands in front of one has the same methods and need not import it.

| Route | |
|---|---|
| `GET /ontology` | The ontology |
| `GET /entities/{type}` | A list, in PostgREST's syntax |
| `GET`, `PUT`, `PATCH`, `DELETE /entities/{type}/{id}` | One entity |
| `GET /links` | Links by `type`, `source_type` and `source_id`, `target_type` and `target_id` |
| `PUT`, `DELETE /links` | Add and remove a link |
| `GET /search?q=` | The search, with `type`, `limit` and `least` |
| `POST /batch` | A list of changes, whole or not at all |

| Status | When |
|---|---|
| 404 | There is no such entity |
| 403 | The view, or what it gave, raised `PermissionError` |
| 422 | A write does not fit the ontology; the answer says what is wrong |
| 400 | A list's query is not in the syntax, or the ontology does not bear it |

| Rule | |
|---|---|
| REST-1 | The ontology and one entity. |
| REST-2 | A list is asked for in PostgREST's syntax, with `select=*` as a client of it sends. |
| REST-3 | `PUT` replaces, `PATCH` sets, `DELETE` removes. |
| REST-4 | A write that does not fit the ontology is 422 with what is wrong, and the body cannot name another entity than the path. |
| REST-5 | Links by their type and either end. |
| REST-6 | The search gives entities with their scores, the best first. |
| REST-7 | A batch is made whole or not at all. |
| REST-8 | Each request is answered by the knowledge that the view gives for it. |

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| An entity type has exactly one identity property, and an entity's id is its value. | So an entity is named by what the ontology already says, with no second key. The cost: a type with no natural key needs a property made for it. |
| A member of the platform's ontology that is not used here is refused: `pole_type`, `unique`, `cardinality`, `kinds`, `imports`, `extensions`. | The platform refuses what it does not know, because a member that is dropped in silence was once a fault there. The cost: a document of the platform is not loaded as it is. |
| `put` replaces and `patch` merges; a batch is the one write of the store. | A group of entities and links is made whole or not at all. |
| A decimal is compared through a floating-point number. | One numeric column for every number. The cost: two decimals that differ after the fifteenth digit compare equal. The value itself keeps each digit. |
| The folding of a search is ours, done before a text reaches the store. | One rule for every store. The store's own tokenizer only cuts trigrams. |
| A search looks at a thousand texts at most. | The score is counted outside the index. The cost: for a query whose trigrams are very common, an entity past the thousandth is not found. |
| The store is not a coroutine; the knowledge base gives each call a thread. | As the host does with the log: the calls are short. |
| A view's refusal is Python's `PermissionError`. | The HTTP surface need not import the piece that refuses. |

## Known limits

- **No gate inside.** Whoever reaches a `KnowledgeBase` itself reads and writes everything. The gate is a piece of its own, put in front by the deployment ([gate.md](gate.md)); access to one's own data is parked.
- **No history.** A value that is replaced is gone. Whether a deployment keeps one, and where, is its own question.
- **No path of more than one link,** no aggregate, and no alias in a list.
- **`ilike` folds only the letters of ASCII** in the SQLite store. The search has no such limit.
- **Lists in PostgREST's syntax are reads only.** A write by a filter, its headers and its ranges are not here.
- **One store is built.** The port is held by rules as tests; no second database has run them.
