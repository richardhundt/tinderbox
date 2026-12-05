# Tools for an agent

The knowledge service as tools of the agent harness. An agent reads the knowledge base through the scopes of the role whose turn it is.

**Status, 2026-12-03:** built on Richard's word ("Yes, the tools"). The plugin, later the same day, with the runtime ("Build it"). Richard has not reviewed the rules.

## What it is for

Richard's intent names "tools" and "knowledge management for the agents". Until this, the two halves of Tinderbox did not touch: the agent harness took tools, and the knowledge service had no agent that used it. These tools join them.

```python
service = KnowledgeService.open("kb")
support = AgentActor(refund, model, toolsets=[KnowledgeTools(service)])
```

| Tool | Its arguments | What the model gets |
|---|---|---|
| `knowledge_types` | None | The types that its role may read, with their properties, the relationships between them, and the enumerations that they use. The model is told to call this first. |
| `knowledge_get` | `type`, `id` | One entity, by its type and its id. |
| `knowledge_find` | `type`; `query`, an object of PostgREST's conditions with `order`, `limit`, `offset` and `select`. With no `query`: the first entities by their id, `limit` of the plugin at most (20). | The entities of one type. |
| `knowledge_search` | `text`; `type`, to look in one type only; `limit`, 10 unless given | Entities by a text: a part of one, or one with a mistake in it. Each with its `score`. |
| `knowledge_neighbours` | `type`, `id`; `relationship`, which must be named; `incoming`, false unless given | The entities one link away: the ones that this entity links to, or with `incoming` the ones that link to it. |

A relationship has a direction, from its source to its target, and `incoming` says which end the entity is. With `placed_by` from an order to its customer:

```python
knowledge_neighbours(type="Order", id="O-9", relationship="placed_by")                      # the customer of the order
knowledge_neighbours(type="Customer", id="C-1", relationship="placed_by", incoming=True)    # the orders of the customer
```

| Tool | What comes back |
|---|---|
| `knowledge_get` | An entity: `{"type": "Customer", "id": "C-1", "properties": {"customer_id": "C-1", "name": "Ada"}}`. A property that is not set is not there. |
| `knowledge_find`, `knowledge_neighbours` | A list of entities in that form. |
| `knowledge_search` | A list of `{"entity": {...}, "score": 0.6}`: the share of the text's trigrams that one property has, 1 for the whole text. |
| `knowledge_types` | `{"types": [...], "relationships": [...], "enumerations": {...}}`, as the ontology has them, of what the role may read. |

A model is told the arguments by each tool's schema. They are written here for whoever writes a prompt about which relationship to follow, or scripts a model in a test.

As a plugin, in a deployment file:

```yaml
- id: knowledge-tools
  name: knowledge-tools
  config:
    roles: [Refund/support]        # the roles that get the tools
```

The plugin offers the tools to those roles, and the agent of each is made with them ([runtime.md](runtime.md)). The entry of the agent names no tools.

**Each tool here reads.** An agent changes the knowledge base by the one message that its turn sends, and by nothing else: the protocol's enactment is what causes a write. So there is no knowledge tool that writes, and the two-phase rule of the harness stands: while the model works it reads the knowledge base, and then its answer is decoded as one message that the engine allows.

**The rule is about the knowledge base, not about every tool.** Richard, 2026-12-05: "the 2-phase thing guards the write-model read-model separation for the protocol and knowledge base interaction. It doesn't preclude skills which have side effects outside of that context." A tool that acts outside the knowledge base, on the files of a workspace or in a shell, comes from an MCP server, and that server confines it.

## It is a surface

`tinderbox.tools` is the second surface over the knowledge service; the first is HTTP. It is a way in for an agent in the same process, and it decides nothing: what a role may read is the gate's and the service's to say, and a tool only asks.

| Step of a call | Who |
|---|---|
| Which role is this call made as? | The tools: the role of the turn, `Protocol/role`, from what the harness hands a tool. |
| What may that role read now? | The service, which asks the gate at each call. |
| The read | `GatedKnowledge`, then the knowledge base. |
| What the model is told | The tools: a result, a failed call, or a call to try again. |

The tools are made once and serve every turn and every role of the protocol.

## As a plugin

`knowledge-tools` is `tinderbox.tools.KnowledgeToolsFor`. It needs the knowledge service and the runtime's `Toolsets`, and it is where the two services meet: neither knows the other.

| Setting | |
|---|---|
| `roles` | The roles that get the tools, each by the name of its protocol. It must be given. |
| `prefix`, `descriptions`, `limit` | As `KnowledgeTools` takes them. |

Each role must be one of the runtime's and one that the gate has. The first is the runtime's to refuse. For the second, the plugin asks the knowledge service for the scopes of each role when it is mounted, and a role that the gate does not have is the service's error then, `RoleGone`. So a deployment whose protocol was not loaded into the gate does not start. Load it first: `python -m tinderbox.service load DIR document.json`.

A role that the gate has and that was granted nothing gets the tools, and each call is refused. That is a grant away from working, and the model is told at each call.

## What the model is told when a read does not go through

| What happened | The model sees | By |
|---|---|---|
| The role may not read the type, or the role is gone | A failed call with the reason: `no scope lets a caller read Ticket: it takes Ticket:read`. It need not try again. | Pydantic AI's `ToolFailed` |
| The entity is not there | A failed call: `there is no Order 'O-9'` | `ToolFailed` |
| The query is not in the syntax, the type has no such property, or a search has fewer than three characters | What is wrong, and a request to call again | Pydantic AI's `ModelRetry` |

## Rules

| Rule | |
|---|---|
| TOOL-1 | There are five tools, and each one reads: after every tool was called, the knowledge base is as it was. Each tool says what it is and what each of its arguments is. |
| TOOL-2 | Each tool gives what the knowledge base has: an entity, a list by conditions and order, a search of one type or of all, the neighbours in either direction. With no limit named, a list gives as many as the tools were made with. |
| TOOL-3 | A call is answered through the scopes of the turn's role, as they are then. The same tools serve another role with that role's scopes; a grant that is taken is gone from the next call; a role that is gone is told so. |
| TOOL-4 | What may not be read and what is not there is a failed call that the model sees. A query that does not fit is tried again, with what is wrong. A type that there is not is refused like one that may not be read. |
| TOOL-5 | The types are the ones that the role may read. A relationship is named when both of its ends may be read, and an enumeration when a readable type uses it. |
| TOOL-6 | The names of the tools and what the model is told of each are the deployment's: `prefix=` and `descriptions=`. A description for a tool that there is not is refused. |
| TOOL-7 | A subclass says which role a call is made as. |
| TOOL-8 | In the agent harness the model reads while it works, is told what it may not read, and then decides. The decision still shows the tools, closed. |
| TOOL-9 | The plugin offers one toolset, over the knowledge service of the deployment and with the settings of its entry, to each role that the entry names and to no other, until it is unmounted. A role that the runtime does not have, a role that the gate does not have, and a description of a tool that there is not each fail the plugin: under a strict start they start nothing. |
| TOOL-10 | The example deployment, `examples/returns-desk/tinderbox.yml`, runs the returns desk to its end with a model of the tests at support: the agent reads the types that its role may read and the shop's policy with the tools that were offered to its role, is told what it may not read, and decides. The run ends by itself when each return is done. |

## A run against a model

By hand, 2026-12-03, on the endpoint that Richard allowed for such runs; no test reaches a model. `examples/returns-desk/agent_desk.py --knowledge DIR` makes a knowledge base with an order for each return and the shop's policy, grants `Refund/support` the scopes to read both, and gives the model these tools in place of the two functions.

| | |
|---|---|
| Returns | 4, each ended; the command ended with 0 |
| Tool calls | 25: `knowledge_types` 7, `knowledge_get` 14, `knowledge_find` 3, `knowledge_search` 1 |
| What the model did first | Called `knowledge_types`, then read the policy `returns` and the order by its id |
| The one refund over 200.00 | Escalated to finance, with the price of the order as the knowledge base has it |

One run of one model. It shows that the descriptions are enough for that model to find its way; it does not show how often.

## Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| A package of its own, `tinderbox.tools`, as a surface. | It needs the actors' turn, the knowledge service and Pydantic AI together. No piece may hold that: the knowledge base knows no agent, and the actors know no knowledge base. |
| The role is read from the turn at each call. | One set of tools serves every role, and a model cannot name its own role. The cost: the tools read the form of the actors' turn. |
| The scopes are asked at each call, not once for a turn. | A grant that is taken is gone at once. The cost: one read of the gate's store for each call. |
| A refusal is told to the model, and does not end the turn. | The model can go on with what it may read. A turn that ended at each refusal would fail for a model that only looked around. |
| `ToolFailed` for what will not change, `ModelRetry` for what the model can put right. | They are Pydantic AI's own two answers, and a failed call does not use up the model's retries. |
| Lists are asked for in PostgREST's syntax, as a mapping of text. | It is the syntax that the knowledge base already answers, and models have seen it. The description gives the operators. |
| What the model is told of a tool is replaced by `descriptions=`; what it is told of an argument is in the method's docstring. | The first is the text that a deployment most wants to change. The cost: an argument's text is changed by a subclass. |
| A list gives twenty entities when the model names no limit. | A model's context is small beside a list of a hundred. |
| No tool lists links by their type alone. | `knowledge_neighbours` answers what an agent asks. |
| The plugin names roles, and an agent's entry names no tools. | Tools are offered to roles through the runtime's `Toolsets`, so what brings tools knows no agent. The cost: to see what an agent has, you read the tools' entry. |
| The plugin asks the knowledge service for each role's scopes at mount, and does not refuse anything itself. | A role that the gate does not have is a deployment set up wrong, and the service's own error says so before anything starts. The surface still decides nothing. |

## Known limits

- **A whole type, not one's own data.** The tools give a role every entity of a type that it may read. An agent that should see only the order of its own return sees every order. Parked by Richard.
- **Nothing ties a read to a turn afterwards.** What an agent read before it decided is in the conversation, and in no record that is kept.
- **The plugin asks the gate once, when it is mounted.** A role that is taken from the gate later still has the tools, and is told at each call that it is gone.
- **The model's own role cannot be widened by a tool,** and cannot be narrowed either: a tool has no argument for it.
- **One run against one model.**
