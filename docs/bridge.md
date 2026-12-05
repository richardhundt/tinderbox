# The bridge

It follows the host's log and writes the facts of each message to the knowledge base. It is the last piece of the first picture: what happens in a protocol becomes something that an agent can read.

**Status, 2026-12-03:** built on Richard's word ("Build it"), after the shape was shown and he had taken Claude's lean for both of its open questions. Richard has not reviewed the rules.

## What it is for

Until this, the knowledge base had only what an operator put there. A role's record has what that role sent and received in one enactment; nothing told an agent what became of another return of the same order. Now:

```yaml
- id: bridge
  name: bridge
  config:
    as: bridge                        # the role that it writes as
    facts:
      Refund:                         # a protocol, by its name
        RequestReturn:                # a message
          - entity: Return
            id: returnId              # the identity, from a parameter of the message
            set: {item: item, reason: reason}
          - link: of_order
            from: {Return: returnId}
            to: {Order: orderId}
        Approve:
          - {entity: Return, id: returnId, set: {decision: decision, label: label}}
        Refunded:
          - {entity: Return, id: returnId, set: {settlement: settlement}}
```

After a return was approved and refunded, the knowledge base has:

```json
{"type": "Return", "id": "R-1",
 "properties": {"return_id": "R-1", "item": "Trail Runner shoes, size 44", "reason": "A full size too small",
                "decision": "approved", "label": "DHL-RET-R-1", "settlement": "refunded"}}
```

and a link `of_order` from it to `Order` `O-1`. An agent reads it with the knowledge tools, as its role may ([tools.md](tools.md)).

## Which facts a message makes

Richard, 2026-12-03, took Claude's lean: the deployment says it, by protocol and message, in the deployment file. It is not in the protocol, so flint-lang is not touched, and the ontology stays the deployment's.

| Line | What it does |
|---|---|
| `entity`, `id`, `set` | The entity of that type and identity is made when it is not there, and each property under `set` gets the value of its parameter. What the entity had stays. |
| `link`, `from`, `to` | The link of that type is added between two entities, each named by its type and the parameter of its identity. Both must be there. |

**A value is a parameter of the message, never a constant.** A message binds each of its parameters once in an enactment. So a fact that is written twice, or late, is the same fact, and the order in which entries are applied does not change what the knowledge base ends with. That is why there is no line like `status: approved`: two messages that set one property to two constants would depend on their order.

**What is checked when the bridge is made,** so that a deployment set up wrong does not start (`BadFacts`): the protocol and the message are there; each parameter is one that the message binds, not one that it leaves unbound; the entity type and each property are the ontology's; the identity is given by `id` and not set a second time; the relationship joins those two types.

**In code.** The step from an entry to changes is one method, `Bridge.changes(entry, ontology)`. The lines above are its default. A deployment that needs more, a value made from two parameters, say, writes a subclass, and what it gives is held to the ontology like any write.

## What it does with the log

| | |
|---|---|
| Which entries make facts | The entry of a message that a role **sent**. The entry of its receipt does not, nor a parked or a released turn: each message makes its facts once. |
| Which values | The parameters of the message: its keys, what it read, what it supplied. |
| One write | The changes of an entry and the place after it, together. |
| Entries that make no fact | They move the place, which is written with the next write, or at the end of what was read. |
| When it is stopped | It first comes to the end of the log: a deployment that stops leaves the facts of each message that was sent. |

**The mark.** How far the bridge has come is a document in the knowledge base, under a name, written in the same step as the facts:

```json
{"offset": 9336, "digest": "…", "set_aside": [{"offset": 412, "error": "NotFound", "why": "there is no Order 'O-9'"}]}
```

The bridge reads it at each start. The knowledge store keeps it and does not read it: it does not know that the number is an offset, or that there is a log ([knowledge.md](knowledge.md)). The log knows nothing of the bridge. This is what Richard asked for of every reader of the log: "each store keeps its own offset and the log knows nothing about it". `digest` is of the entry before the offset; a mark whose log ends before it, or has another entry there, is `MarkDoesNotFit`, and the bridge does not start.

## An entry that cannot be applied

Richard took Claude's lean here too: it is set aside, and the stream goes on.

| | |
|---|---|
| What cannot be applied | What the knowledge base refuses: a value that the ontology does not take, a link to an entity that is not there, a scope that the bridge's role lacks. |
| What happens | Its offset, the name of the error and what the error says are kept in the mark. A line is written at the level of an error: `NOT APPLIED the entry at offset 412 (NotFound: there is no Order 'O-9')`. |
| Later entries | Applied as usual. A later fact of the same entity may then be set aside as well, when the entity was not made. |
| Tried again | At each start, and by `bridge.retry()`, the earliest first. What goes through leaves the list. An operator has it done over HTTP: `POST /consumers/{name}/retry`. |
| Any other error | A fault: a store that cannot be written. It ends the run. Under the kernel the bridge's plugin is then `failed`, and the deployment stops when it runs with `--strict` or under a supervisor with `give_up: stop`. |

## The consistency model

**The dispatcher does not wait for the bridge.** Both follow the log, and neither knows the other. So an agent can be asked before the facts of the entry that caused its turn are written. Its own record is complete; what can lag is what it reads of other roles and other enactments. A missing fact never changes what a role may send; it can change which message an agent picks.

This has a decision record, at Richard's word, with the strengthening that was left out: [0001](contributing/decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md).

## Through the gate

As a plugin the bridge writes through the gate of the knowledge service, as the role that its entry names under `as`, `bridge` when it names none. The role need be no role of a protocol. The operator grants it what its facts take:

```bash
python -m tinderbox.service grant kb bridge Return:write     # to make and add to a return
python -m tinderbox.service grant kb bridge Order:read       # to link a return to its order
python -m tinderbox.service grant kb bridge knowledge.marks:read
python -m tinderbox.service grant kb bridge knowledge.marks:write      # to keep its place
```

A role that lacks one is the service's refusal when the plugin is mounted: the plugin is failed, and a strict start starts nothing ([plugins.md](plugins.md), "A wrong deployment"). The scopes are asked for each batch, so a grant that is taken is gone from the next write, and the entry is set aside.

`marks` is the service's own noun, like `grants`. A `*` for the noun is every entity type and does not reach it: whoever may write every type may not for that move the bridge's place.

## The classes

```python
class Bridge:
    def __init__(self, log, knowledge, protocols, facts, *, name="host-log", idle=0.5, batch=100)
    async def seen(self) -> Knowledge                      # a step: the knowledge base for a batch
    def changes(self, entry, ontology) -> list[Change]     # a step: the changes of an entry
    def aside(self, kept, error) -> None                   # a step: an entry was set aside
    async def run(self) -> None                            # from its mark, until stop
    def stop(self) -> None
    async def position(self) -> Position                   # the offset, the digest, what is set aside
    async def retry(self) -> list[int]                     # the offsets that went through this time
    async def rewind(self, offset=0) -> None               # apply again from there
```

| Plugin | Class | Needs | Provides | Settings |
|---|---|---|---|---|
| `bridge` | `tinderbox.bridge.BridgePlugin` | `Log`, `Runtime`, `KnowledgeService` | `Bridge` | `as`, `facts`, `mark` |

**A rewind** puts the bridge at an offset of the log, and each entry from there on is applied again. It is for a deployment whose facts were changed: a bridge with new facts goes on from its mark, and what is before the mark stays as it was until the bridge is put at the start.

**Two bridges** on one knowledge base have two marks, each under its name (`mark`).

**To an operator it is a consumer of the log.** The plugin attaches the bridge to the runtime by the id of its entry, until it is unmounted. An operator of the runtime then sees how far it has come and what it set aside, and has it retry and rewind while the deployment runs: `GET /consumers`, `POST /consumers/{name}/retry`, `POST /consumers/{name}/rewind` ([runtime.md](runtime.md), "The consumers of the log").

It is a **surface**, as the tools are: it is where the runtime's log and the knowledge service meet. It decides nothing: which facts a message makes is the deployment's to say, and whether they are written is the knowledge service's.

## What the knowledge piece got

| | |
|---|---|
| A mark | `KnowledgeBase.apply(changes, mark=(name, document))` keeps a JSON document under a name in the same step as the changes, and `mark(name)` gives it back. The store has a table for it. The file form of the SQLite store is 3: a knowledge base of form 2 is refused and is made again. |
| A merge | `Merge(type, properties)`, the change `{"op": "merge"}`: set some properties of an entity, which is made when it is not there. `Put` puts each property in the place of what was there, and `Patch` needs the entity to be there. It is a change like the others, also over HTTP in a batch. |

## Rules

| Rule | |
|---|---|
| FACT-1 | A fact is an entity with its properties, or a link between two. A message that the deployment names nothing for makes no fact. What is neither kind, has another member, or names two entities at one end is refused where the deployment file is read. |
| FACT-2 | Facts that do not fit the protocols and the ontology are refused: a protocol, a message or a parameter that is not there, a parameter that the message leaves unbound, an entity type, a property or a relationship that the ontology does not have, the identity set a second time. |
| BRIDGE-1 | The facts of each message are in the knowledge base: each value is the one that its message bound, each return is linked to its order, and the bridge is at the end of the log with a digest of the last entry and nothing set aside. |
| BRIDGE-2 | A message makes its facts once, from the entry of its send. The entry of its receipt, a parked and a released turn, a message with no facts named, and an entry of a protocol that the bridge was not given make none, and the bridge passes them. |
| BRIDGE-3 | An entry that is applied again, or late, gives the same facts: the whole log a second time, and the entries in the reverse order. |
| BRIDGE-4 | An entry that cannot be applied is set aside with its offset and the reason, that is said, and the stream goes on. It is tried again when asked and at each start, the earliest first; what goes through leaves the list. |
| BRIDGE-5 | A bridge goes on from its mark and reads nothing below the entry before it. The facts and the mark are never apart: a bridge whose write fails, at any of them, leaves exactly the facts of the entries before its mark, and the next comes to the same end. |
| BRIDGE-6 | A mark that is not of this log is refused: the log ends before it, or has another entry before it. A rewind puts the bridge at a place of this log. |
| BRIDGE-7 | A rewind applies the log again from an offset: after the facts were changed, each message makes what is named for it now. It keeps what was set aside before the offset and drops what was set aside from it on. It moves a bridge that runs. |
| BRIDGE-8 | The steps are the deployment's to change: which changes an entry makes, written in code, and what is done when an entry is set aside. Two bridges have two marks. A bridge that is asked to stop first comes to the end of the log. Facts that do not fit are refused when a run begins. |
| BRIDGE-9 | A deployment writes the facts of its messages through the gate, as the role of its entry. A grant that is taken is gone from the next write, and the entry is set aside in the service's words; granted again and tried again, the facts are there. Started again, it goes on from its mark. The bridge is a consumer of the runtime's log by the id of its entry, until it is unmounted. |
| BRIDGE-10 | A role that lacks a scope that the facts or the mark take, facts that do not fit, and a deployment with no knowledge service leave the bridge's plugin unmounted: under a strict start they start nothing. A `*` for the noun does not reach the marks. |

[knowledge.md](knowledge.md) has STORE-10, KB-10 and KB-11 for the mark and the merge, and [server.md](server.md) VIEW-9 for their scopes. TOOL-10 runs the example deployment with its bridge.

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| **Only parameters, no constants.** | See above: it is what makes "at least once" and "late" safe. The cost: a status that is a word of the deployment's cannot be written; it is read from which properties are there. A subclass can still write one, and then order matters for it. |
| **An entity line merges, by a new change of the knowledge base.** | The bridge would else read each entity to choose between making and adding, and the two would not be one step. The cost: the knowledge base has one change more. |
| **It writes as a role of its own.** | "One gate" stays true. Writing as the sender's role would hand the scope to write to every token of that role. |
| **`marks` is a noun of the service, out of reach of `*`.** | The place of the bridge is not knowledge. Whoever may write every type should not be able to move it by the way. |
| **The whole entry is set aside, not the one line of it.** | An entry is one write. The cost: a link whose target is missing keeps the entity of the same entry from being made, and then each later fact of that entity is set aside too, until the retry. |
| **Facts are added and set, never removed.** | It matches the log. A fact that was wrong is put right by the operator. |
| **A changed mapping is applied by a rewind, and by nothing else.** | Applying again is safe, and when it happens is the operator's to say. The cost: a rewind reads the log from the offset, and there is no command for it yet. |
| **A stopping bridge comes to the end of the log first.** | A deployment that ends then has the facts of what was sent. The cost: with much left to apply it can take longer than the kernel's grace, and is then cancelled; the rest comes at the next start. |
| **It is a surface.** | It joins the two services, and a service may not import a service. The word fits loosely: its caller is the log. |

## Known limits

- **An agent can be asked before the facts of the entry that caused its turn are written.** See "The consistency model" and record 0001.
- **An operator is not told of what is set aside; it asks.** The line in the program's log says it once, and `GET /consumers` whenever it is asked. No command reaches the bridge of a deployment that does not run; a start tries again.
- **Only messages that a role of this deployment sent make facts.** A message received from another host has no entry of a send here; there is no transport yet.
- **A fact is one parameter.** Nothing combines two, or changes a value on the way, but a subclass.
- **The knowledge base is not made from the log alone.** An operator writes to it too, so it cannot be thrown away and made again from the log; what the bridge wrote can, by a rewind.
- **A knowledge base of the form before this one is refused.** It is made again: `python -m tinderbox.service create`.
