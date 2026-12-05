# Project intent

What Tinderbox is for, what belongs in its core, what belongs in an extension, and how to tell which a proposal is.

**Status, 2026-12-02:** the intent is Richard's, in his words below. Claude's first version of this document read the intent as "run protocols in practice, and stay small"; he said it "needs work" and gave the statement that this version is built on. What is between his quotes is Claude's reading, and his to correct.

## The intent

> "Tinderbox is an minimal but extensible runtime stack for hosting Agent Interaction Language protocols while being useful in real world applications. That means the two-phase propose-dispose, agent loop, human in the loop, tools, access control, decision models and other useful features. If it doesn't have a feature, it should be easy to add plugins (see Cordis from DeepSeek). Extensions could include A2A, MCP, AG-UI, transaction signing and more." (Richard, 2026-12-02)

And, a little later the same day: "I forgot knowledge management for the agents". So the list of what it means has that too.

Three words in it do the work.

| Word | What it asks |
|---|---|
| **Minimal** | The core has what hosting a protocol usefully needs, and no more. A reader can hold it in mind. |
| **Extensible** | What the core does not have is added from outside it, as a plugin, without changing the core. Adding one is easy. |
| **Useful** | It runs real work: a model that cannot say what the protocol does not allow, a person in the loop, tools, access control, knowledge that agents can read and write. Not a demonstration of the engine. |

What it hosts is fixed: protocols written in Agent Interaction Language, compiled to flint-lang's protocol document and decided by flint-lang's engine. Tinderbox is the runtime around that engine.

## What the stack has

The features that he names, and where each stands on 2026-12-02.

| Feature | What it is here | Stands |
|---|---|---|
| Hosting a protocol | A host keeps the record of each role, as a durable log folded through the engine. Dispatch runs by the log. | Built: [log](../log.md), [host](../host.md) |
| Two-phase propose-dispose | What acts as a role proposes one message; the engine disposes. In the agent harness the model first works, with tools that only read the knowledge base, and then its answer is decoded as one message that the engine allows. The rule guards the knowledge base: a write to it comes from a message. It does not rule out a tool with effects elsewhere, which an MCP server brings (Richard, 2026-12-05; [tools](../tools.md)). | Built: [actors](../actors.md) |
| Agent loop | The agent harness, on Pydantic AI, with limits, retries, and a turn that is parked for an operator when it cannot go on. | Built |
| Human in the loop | A person takes part as a role: with a token for the role, over HTTP, it reads the role's turns and sends a filled template; the engine's word is the status. An operator releases a parked turn while the deployment runs. A form for a page is made from the same templates. | Built: [runtime](../runtime.md), "Somebody from outside". No page with a session yet. |
| Tools | The harness takes tools. `KnowledgeTools` are five tools that read, over the knowledge service, answered through the scopes of the turn's role. | Built: [tools](../tools.md). As a plugin they are offered to roles, and the agent of a role is made with them. |
| Plugins | A kernel that mounts plugins from a YAML file, by the services that they need and provide. | Built: [kernel](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md). It mounts the knowledge server and, since 2026-12-03, the protocol side: the log, the runtime and an actor for each role ([runtime](../runtime.md)). |
| Access control | The scopes of a role of a protocol, principals with keys and tokens, and a knowledge base behind both. | Built for the knowledge base: [gate](../gate.md), [identity](../identity.md), [server](../server.md). For the runtime, a token for a role is the right to act as it; no scope is asked. |
| Decision models | A decision model acts as a role: it chooses the message and each value among enumerations. | Built |
| Knowledge management for the agents | A knowledge base that agents read: entities and relationships held to an ontology, lists and a search, behind the scopes of a role, as tools and over REST. The facts of each message are written to it from the host's log, as the deployment says. | Built: [knowledge](../knowledge.md), [server](../server.md), [tools](../tools.md), [bridge](../bridge.md). An agent does not write to it but by the message that its turn sends. |
| Other useful features | A retry policy for a turn that fails, and turns parked for an operator. | Built |

## What is added from outside

> "If it doesn't have a feature, it should be easy to add plugins (see Cordis from DeepSeek)."

**Extensions that he names:** A2A, MCP, AG-UI, transaction signing, "and more". MCP is built as the plugin `mcp` ([mcp](../mcp.md)), and AG-UI's events are what a trajectory keeps. The others are not built. Each is an extension and not part of the core. The founding note had A2A and AG-UI under "What is left out"; they are left out of the core, and named now as things a plugin adds.

**What Cordis is,** as read from web pages on 2026-12-02 and not from its source: a plugin framework that DeepSeek's agent harness is built on. Its kernel mounts and unmounts plugins and tracks what each depends on. A plugin declares the services that it needs and waits until they are there; what a plugin registered is removed with it. In that harness the model adapter, the tools, the storage, the agent loop and the UI are each a plugin.

**What Tinderbox has: a kernel, and seams for it to use.** The kernel was built later the same day ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md)): a plugin says which services it needs and provides, a deployment is a YAML file after Cordis's, and what a plugin registered is undone when it is unmounted. It mounts the knowledge server, and since 2026-12-03 the runtime of the protocols with its actors ([runtime.md](../runtime.md)). The seams are what a plugin adds through:

| Seam | What can be added through it |
|---|---|
| An actor is a function or a class with a method for each step; as a plugin, a subclass of `RoleActor` | Another way to act as a role |
| `Toolsets`, where tools are offered to roles | Tools for an agent: the plugin `mcp` offers an MCP server's |
| A port for each store | Another database |
| A surface over a service | Another way in beside HTTP |
| Prompts as templates; a policy, a clock, a hasher handed in | Another behaviour, with no edit of a source |
| The envelope of an entry, which the host keeps and does not read | A signature beside a transaction |

**What it does not reach yet:** the host has no step before a message is sent or received, which signing needs; and the runtime has no HTTP surface. So of the extensions that he names, a plugin can today add routes to the knowledge server, tools to an agent, and an actor to a role, and cannot yet sit between two hosts.

## What the core does not carry

Said by Richard while the first packages were built. Each is about the core; an extension may bring what it needs.

| Not in the core | His words |
|---|---|
| The breadth of the platform: a second plane, a database that every component shares, a control plane, a Studio | "What we built has the kitchen sink." And: "This whole thing still feels extremely tightly coupled." |
| Tenants | "multi-tenancy is not a requirement for Tinderbox. This is the 'lite' version, after all." |
| A general system of access rules | "the RBAC system for our purposes is not general. It's designed to load and work with protocols. Otherwise go use Keycloak or something else." |
| A bi-temporal store | "no bi-temporal data model (timestamps would be enough)" |
| A table for each type | "without having to project the ontology into DDL statements and a fixed table-per-type schema" |
| A second rule about what a role may send | The engine is flint-lang's. Nothing here decides it again, and the knowledge base never changes it. |
| Consensus: an order between two agents, or a place that holds a whole enactment | flint-lang has neither. |

## What keeps it minimal and extensible

The intent is kept by how the code is built; [engineering-principles.md](engineering-principles.md) has each with his words.

- **One concern for each piece,** and pieces that import nothing of each other: "loosely coupled pieces that have a *clear separation of concerns* so that we don't end up with the same spaghetti we had before."
- **Storage behind a port:** "each storage layer should be cleanly replaceable by a different store without interfering with the other two."
- **A service with no HTTP, and a thin surface over it.**
- **Familiar tools:** "FastAPI, Pydantic, Pydantic AI are all on the table."
- **Behaviour that a deployment changes without editing a source.**

These are also what a plugin mechanism will stand on: a piece with one concern and no import of another is already close to something that can be mounted.

## How to use this document

When a proposal comes up, ask in this order.

1. **Is it needed to host a protocol usefully?** Then it is a candidate for the core. The table "What the stack has" is the measure: is it of that kind?
2. **Is the need already covered?** [primitives.yaml](architecture/primitives.yaml) is the map of what there is to build with. If a primitive covers the need, the answer is a no, and the no is a [decision record](decisions/index.md) that names the primitive.
3. **Could it be added from outside?** A protocol of another project (A2A, MCP, AG-UI), a way of proving who sent what (signing), a second way in, another store: these are extensions. The core gets the seam that the extension needs, and not the extension.
4. **Does it trip a wire?** The tripwires are in [PRINCIPLES.md](../../PRINCIPLES.md), still proposed. Then it is Richard's to decide before anything is built.

## What is still open

- **Plugins for the host side:** a service over the log, the host and the actors, and a step in the host before a message is sent or received.
- **What an agent can rely on of the knowledge base.** The bridge is built; the dispatcher does not wait for it ([record 0001](decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md)). The strengthening is named there and not built.
- **Access control for the host:** who may submit as a role.
- **Access to one's own data:** "That leads inevitably to row-level access control with all the complications as to what that means for relationship traversal." Parked.
- **Transport between two hosts,** and a second log on Kafka.
- **The licence,** and where the repository lives.
