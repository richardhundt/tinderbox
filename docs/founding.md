# Founding note

Written 2026-12-02 from a design conversation between Richard and Claude, held on 2026-12-01 and 2026-12-02 in a session of the platform repository. It is the starting point for work here, so that nobody needs that transcript.

- Where a line says **Richard**, it is his decision or his words.
- Where it says **proposed**, it is Claude's, and Richard has not confirmed it item by item.
- Where it says **argued**, nobody has proved it or run it.

*Correction, 2026-12-05:* what this document calls a filler is called an **actor** since that day. `fillers.md` is [actors.md](actors.md), the package `tinderbox.fillers` is `tinderbox.actors`, and the rules FILL-1 to FILL-6 are ACTOR-1 to ACTOR-6. The text below keeps the words of its time.

## In one paragraph

Tinderbox runs the protocols of flint-lang in practice, and it is small. A tinderbox holds flint, steel and tinder: what is needed to make fire, in one small box. A host keeps the record of each agent durable in a log. Role fillers propose messages, and the engine of flint-lang decides. A knowledge base stands alone behind one gate. It is the useful part of the platform, built again with the coupling taken out. Nothing is built yet.

**The intent, in Richard's words, 2026-12-02:** "Tinderbox is an minimal but extensible runtime stack for hosting Agent Interaction Language protocols while being useful in real world applications. That means the two-phase propose-dispose, agent loop, human in the loop, tools, access control, decision models and other useful features. If it doesn't have a feature, it should be easy to add plugins (see Cordis from DeepSeek). Extensions could include A2A, MCP, AG-UI, transaction signing and more." And then: "I forgot knowledge management for the agents". The paragraph above is Claude's, from the first day; where the two differ, his holds. [contributing/project-intent.md](contributing/project-intent.md) works it out. A first plugin mechanism, the kernel, was built the same day; see "The kernel, built" below.

## Names

| Name | What | Where |
|---|---|---|
| flint-lang | The protocol document, the pure engine, the reference verifier and Agent Interaction Language. Version 0.1, 2026-12-02. It was called Spall until 2026-11-26. | `~/Code/flint-lang` |
| the platform | The prototype that flint-lang was struck from. It has the kitchen sink: two planes, one database, a control plane, a knowledge graph, an agent runtime, a Studio. | `~/Projects/flint-platform` |
| Tinderbox | This project. Richard named it on 2026-12-02: "Tinderbox it is." It was called flint-lite for its first day; his words of that day say so, and the directory still has that name. | `~/Code/flint-lite` |

## What Richard said

| Subject | His words |
|---|---|
| The start | "Okay, let's do this. I've checked out ~/Code/flint-lang for the engine and created ~/Code/flint-lite. I'd like you to start the project in flint-lite." (2026-12-02) |
| The question | "If we were to start over, build everything again, the what would it look like?" (2026-12-01) |
| The shape, as he asked it | "Have a loosely coupled knowledge base with a single ACL layer in front of it. Like a standalone system that you could put behind a REST API. Then a layer which holds the agents runtime and glues together the engine and the knowledge base?" |
| The log | "Okay, so an agent runtime with a durable log." And, of the engine: "This thing can run on Kafka, for example. I think that's a nice property." |
| Lite | "I'm thinking of a "lite" version. What we built has the kitchen sink. I could imaging something running with a sqlite database and FTS for the knowledge base, no bi-temporal data model (timestamps would be enough), and perhaps a Kafka broker for the log as a source of truth." |
| The aim | "More broadly, if we were to build it again, what would we do differently? This whole thing still feels extremely tightly coupled." |
| What the engine leaves to others | "The spall project […] is designed to have adapters and middleware handle things like encryption, authorization, agent integration and so on." |

"Okay, let's do this" came after Claude's answer to the last two rows: a table of the lite version and a table of what to do differently. So that answer is taken as the direction. It is written below as **proposed**, because he did not confirm it item by item, and because one part of it was wrong when it was said (see "What the peer model changes").

## What flint-lang gives

Read from flint-lang at commit `0955ceb` (version 0.1), 2026-12-02: its README, its principles, and sections 9.1 to 9.10 of its specification.

| Fact | Where |
|---|---|
| Each agent keeps its own record of an enactment. No place holds the whole enactment, and no place decides an order. | README; founding note, "The peer model (2026-12-01)" |
| The engine is seven pure functions: `initial_record`, `enabled`, `decide`, `receive`, `apply`, `sent_message`, `done`. | `src/flint/engine/engine.py` |
| A record has each value once. Two records with the same messages are equal, whatever order the messages came in. | `UNI-1`, section 9.10 |
| A message can arrive late, in any order, and more than once. A second arrival is `duplicate`, and the record does not change. | `RCV-5`, section 9.9 |
| A caller that keeps the accepted outcomes can make the record again, in any order. | note of `ENG-2`, section 9.5 |
| One demand on a deployment: an agent sends from one copy of its own record. | principle 3 |
| A caller that runs several agents together can keep their messages in one record. Each message between them is then received at once. That is not the same as a record each: a role can send earlier than it could alone. | README; note of section 9.3 |
| The engine does not know who sent a message, how it moved, or where a record is kept. | section 2 |
| A loader refuses a protocol document that no verdict shows safe. | `CONF-4` |

## The architecture (proposed)

```text
 role fillers                      host                          consumers of the log
 ────────────                      ────                          ────────────────────
 rule (a function) ─┐                                            ┌─ transport to other hosts
 language model    ─┤ transaction ┌─────────────────────┐ entry  ├─ bridge to the knowledge base
 person (a form)   ─┼───────────▶ │ flint-lang's engine │ ─────▶ ├─ effects (mail, payment, a tool)
 service           ─┘             └─────────────────────┘ (log)  └─ "done" changed, wake a role
      ▲   templates, for one role        │
      └──────────────────────────────────┘
      │ reads, through the gate
      ▼
 knowledge base: SQLite and full-text search, behind one gate, over REST
```

| Piece | What it is | It depends on |
|---|---|---|
| Engine | flint-lang, as a library. | nothing |
| Log | A durable list of entries. A port with three operations: append, read from an offset, subscribe. | nothing |
| Host | Keeps the records of the agents that it runs, as the log folded through `apply`. Hands a filler's transaction to `decide`, and a message from another host to `receive`. Checks who may submit as a role. | engine, log |
| Role filler | Fills one role: templates in, one transaction or nothing out. | the form of a template |
| Knowledge base | Facts, with full-text search. It answers a read with rows and a receipt. | the form of a fact and of a receipt |
| Gate | The one place that says what a principal may read or write in the knowledge base. | the knowledge base's own data |
| Bridge | A consumer of the host's log that writes facts to the knowledge base, through the gate. | the forms of an entry and of a fact |
| Registry | Protocol documents by hash, and who fills which role. In lite: files. | the protocol document |

### What the peer model changes

Claude's sketch of 2026-12-01 had a host that puts the transactions of an enactment in one order, and one log for a whole enactment. That was read from flint-lang as it was on 2026-11-30, with one record for an enactment. Richard decided the peer model on 2026-12-01, and said in this conversation that the sequencer "has been addressed". So:

- There is no order to decide. A host keeps a log for the agents that it runs, and no host has the whole enactment unless it runs every role.
- What arrives can be applied in any order (`UNI-1`). The one thing that a host puts in order is the sends of one record: it decides each against the record as it stands and appends before it decides the next. That is flint-lang's principle 3.
- At-least-once delivery is enough, in the log and between hosts: a repeat is `duplicate`.
- So Kafka needs no "one writer for a partition" for what is received. It still fits as the log, and as the transport between hosts.

### The log

- An **entry** is an accepted outcome of the engine, with an envelope beside it. The envelope has what the engine does not read: which filler sent it, when, the receipts of what the filler read, later a signature.
- A record is not stored as truth. It is the entries of its agent and enactment, folded through `apply`. A host can keep the folded record as a cache.
- **The log append is the one synchronous write.** Everything else can be deleted and built again from the log.
- **Time is the offset in the log.** Richard said that timestamps would be enough; Claude's proposal is the offset, because offsets have one order and clock times do not. An entry can carry a clock time for people to read.
- First a log in SQLite, on one node. Kafka is the second implementation of the same port, for several processes.

### Role fillers

- A filler is handed the message templates of its role, and never a record. This is flint-lang's driver and mapper.
- A filler proposes one transaction or nothing. The engine decides. A filler has no other effect: what happens in the world happens after the entry is in the log, in a consumer of the log.
- The kinds: a rule written as a function; a language model, through an agent SDK that is not ours, with the JSON Schema of flint-lang's adapter for constrained output; a person, through a form made from the same schema; a service.
- The host does not know which kind fills a role.
- **Corrected 2026-12-02 (Richard):** the line above that says "an agent SDK that is not ours" is reversed. Tinderbox owns the agent loop and has provider plugins of its own; the call of a model stays a function at the seam. See "The fillers, in part".

### The knowledge base

- SQLite with FTS5, one file for each tenant. No bi-temporal model (Richard).
- **Proposed: the file is a projection.** Each write to the knowledge base is an entry in a log, and the file is those entries applied. Then "as of offset N" needs no history in the file: apply the log up to N into a scratch file, and ask there. It is slow, and an audit is rare.
- A read returns rows and a **receipt**: the query, the offset that the file stood at, and a hash of the rows. The host keeps the receipt in the envelope of the transaction that the filler then sends. So "what did this role see when it decided" has an answer later.
- What lite gives up: "what was true on a date", as distinct from "what did we know at offset N"; reading your own write inside one transaction, which becomes "wait until the file is at offset N"; fast reads of the past.
- **The knowledge base never changes what a role may send.** Only the record does. A filler reads the knowledge base to choose values.

### Access: three questions, kept apart

| Question | Who answers |
|---|---|
| What may this principal read or write in the knowledge base? | The gate. |
| Who may submit a transaction as this role? | The host. flint-lang leaves "who sent it" to the caller. |
| What does a role know inside an enactment? | The protocol: a template has only what its role has seen. |

Proposed and not designed: one form of statement, which pairs an action with data, for the first two.

### A tenant is a directory

A tenant has a log and a knowledge-base file of its own. No query has a tenant filter, and no row has a tenant column.

**Corrected 2026-12-02 (Richard):** "multi-tenancy is not a requirement for Tinderbox. This is the "lite" version, after all." So there is no tenant here at all: a deployment is one directory, with a file for each store. Whoever wants two runs two. What stands: no row has a tenant column and no query a tenant filter.

## What is left out

Not built unless Richard asks for it: a second plane in another language; a database that every component shares; a bi-temporal model; a control plane of declared resources; the ontology life cycle; the Studio; every upload made into a PDF; A2A and AG-UI.

**Corrected 2026-12-02 (Richard), a second time:** "Extensions could include A2A, MCP, AG-UI, transaction signing and more." A2A and AG-UI are left out of the core, and are named as things that a plugin adds.

**Corrected 2026-12-02 (Richard):** this list also had "an agent runtime, model providers and tools of our own" and "the Rete rules engine". He asked for the first on that day: "Tinderbox is essentially still an agent harness". Of the second he said that a logic role can be filled by "a Rete engine if we choose", so it is not ruled out. See "The fillers, in part".

## What is kept from the platform

Learned there, and carried over as principles: the log comes first and every other store follows it; a filler proposes and the engine decides; a protocol is known by its hash and loaded only with a safe verdict; one gate; fail loud.

## Open, in the order they block work

1. **The name of the package and its layout.** flint-lang's distribution is `flint`, a namespace with no module at the top. Claude's lean: the distribution `flint-lite`, and one import package for each piece, so that no piece can import another by accident. **Built that way on 2026-12-02, as Claude's choice:** Richard was asked with the first step and answered "Yes, build the log", with no word on the name. The distribution was `flint-lite`; the pieces were packages under `flint_lite`, which had no module at the top; a test holds that no piece imports another (`tests/test_pieces.py`). It is his to change, and a rename now touches one package. **Richard, later the same day: "Yeah, we'll change the name. I can't think of one yet. Any ideas?"** Claude offered Tinderbox (its lean), Hearth, Firesteel, Chert and Ember, none checked for a clash. **Decided by Richard the same day: "Tinderbox it is."** Applied at once: the distribution is `tinderbox`, the pieces are packages under `tinderbox`, and the documents say Tinderbox. The layout is as it was: one package for each piece, no module at the top. Not checked: whether another project has the name. The form of an entry is named `host.entry/1`, without the project's name, so that a rename does not change what is in a log.
2. **One log or two.** The host's entries and the knowledge base's writes can be two streams, each owned by its component, with the bridge between them. Or one log for a tenant. Claude's lean: two streams, because the knowledge base is to stand alone. **Settled 2026-12-02 (Richard):** the knowledge base has no log at all. Where the truth lives is "a broader system design question", and the knowledge base does not "know or care".
3. **The form of an entry, of the envelope and of a receipt.** They are this project's data forms, and the pieces couple through them. The entry is built as Claude's choice (2026-12-02, [host.md](host.md)): a kind, a role, the seed and a sent message of flint-lang. The envelope is an object that the host keeps and does not read. The receipt is not designed. A second form, `host.turn/1`, has a turn that is parked or released (2026-12-02, at Richard's word: "Write it to the log").
4. **What a filler is handed beside its templates.** flint-lang's driver found that templates alone are not enough for every mapper: a role cannot see what it has sent. **Decided by Richard, 2026-12-02: its role's record.** He was asked with three options (templates only; the role's record; the record and the role's messages in the order they came) and chose "Its role's record". The host keeps one record for each role, with only what that role sent or received, so the record tells a filler nothing that its role has not seen. Built the same day: a turn ([fillers.md](fillers.md)).
5. **How a deployment says which facts an accepted message makes.** The platform had `project` blocks in a charter; flint-lang left them out.
6. **The statements of the gate**, and whether the host uses the same form. **Discussed 2026-12-02, not built:** a role of a protocol is the role of the gate ("Why can't they just mean the same thing?"); a grant is a scope `noun:verb` on a type of the ontology; the gate knows no principal, "Some outer layer does"; it is "not general. It's designed to load and work with protocols. Otherwise go use Keycloak or something else", with scopes outside any protocol as a convenience. Access to one's own data is parked by him: it "leads inevitably to row-level access control". **Built 2026-12-02 (Richard: "Build the gate"), for the knowledge base;** see "The gate, built" below and [gate.md](gate.md). Still open: whether the host uses the same form for who may submit as a role, and access to one's own data. **The outer layer that knows principals is built too, 2026-12-02:** [identity.md](identity.md), behind the knowledge server ([server.md](server.md)).
7. **Transport between two hosts.** The first version can run every role on one host.
8. **Whether the platform's rules engine comes over** as a kind of role filler.
9. **The licence.** flint-lang is Apache-2.0.
10. **Where the repository lives.** It is a local repository with no remote.

## Order of work (proposed)

1. This repository, its principles and this note. Done, 2026-12-02; the principles wait for Richard.
2. The log: the port, and its SQLite implementation, tested alone. Done, 2026-12-02 (Richard: "Yes, build the log"); see "The log, built" below.
3. The host: records as folds of the log; submit and receive. The test: flint-lang's returns desk runs to done with function fillers, the process is stopped in the middle, and a new process ends the run from the log alone. Done, 2026-12-02 (Richard: "Yes, build the host"); see "The host, built" below.
4. Role fillers: a function, then a person's form, then a language model. The turn and the person's form are done, 2026-12-02 (Richard: "Yes, the fillers"). The language model is the agent harness, which he asked for the same day; done, 2026-12-02 (Richard: "Yes, build it"), and built again the same day on Pydantic AI at his word; see "The agent harness, built twice" below. The filler for a decision model is done, 2026-12-02 (Richard: "Build the decision-model handler"); see "The decision filler, built" below.
5. The knowledge base: entities and relationships held to an ontology, lists, a search by trigrams, the REST surface. Tested alone, with no host. Done, 2026-12-02 (Richard: "bring the parser over and build the knowledge base"); see "The knowledge base, built" below. Its scope was narrowed in the talk before: no log, no receipts and no gate inside it. The gate is a piece of its own: done, 2026-12-02 (Richard: "Build the gate"); see "The gate, built" below.
   The knowledge server, not in this order when it was written: done, 2026-12-02 (Richard: "Okay, build it"); see "The knowledge server, built" below.
   The kernel, the knowledge tools and the runtime, likewise not in this order: done, 2026-12-02 and 2026-12-03; see the sections of those names below.
6. The bridge from the host's log to the knowledge base. Done, 2026-12-03 (Richard: "Build it"); see "The bridge, built" below.
7. A second log on Kafka; transport between two hosts.

Each step ends with something that runs alone. A step starts on Richard's word.

## The log, built (2026-12-02)

On Richard's word: "Yes, build the log". The rules and what they rest on are in [log.md](log.md).

**What is there.** `tinderbox.log`: the port (`append`, `read`, `end`, `wait`), `follow` over the port, a log in one SQLite file, and the same from a shell with one JSON value on each line. It imports the standard library and nothing else.

**Run.** 47 tests, about 6 seconds: each rule of `log.md` against the SQLite log; the file's own refusals; and the shell, each call a process of its own. Among them: an entry is there after its process is killed; a follower in one process prints what another process appends; three processes and four threads append at the same time and each entry is at the offset that its append returned. Pyright finds nothing.

**Claude's choices, each for Richard to change.**

| Choice | Why |
|---|---|
| A log is one list with one order. There are no partitions and no keys. | "Time is the offset" needs one order. On Kafka a log is then a topic with one partition. |
| An entry is any JSON value, and the log does not read it. | The log knows nothing of an outcome or an envelope, so it needs no other piece. |
| The port has four functions, not three: `end` and `wait` beside `append` and `read`; `follow` is written once over them. | A reader needs the end to say "the file stands at offset N", and a second log should not write `follow` again. |
| A value that is not JSON is refused, and Python's quiet conversions are not made (a tuple to a list, a number to the name of a member). | What is read back is equal to what was appended. |
| Making and opening are two functions. | A wrong path does not make an empty log without a word. |
| The file itself refuses a change or a removal of an entry. | The log is the truth, and other programs can open the file. |
| The functions block; there is none for `asyncio`. | SQLite is local and quick. A host with an event loop calls them in a thread. |
| No append that depends on where the end is; no several entries in one append. | Nothing needs them yet. The host's step decides. |
| `synchronous = FULL` without `fullfsync`. | See the next paragraph. |

**One thing for Richard to know.** As built, an entry outlives its process. On macOS it is not safe against a loss of power: that needs SQLite's `fullfsync`, and an append then takes 3.45 ms in place of 44 µs (measured here). On Linux the setting as built reaches the disk. Claude's lean: leave it, and say so in `log.md`, which it does.

**Lines.** Source 369, tests 492, `log.md` 74, `pyproject.toml` 26. Nothing was removed: the repository had no code.

## The host, built (2026-12-02)

On Richard's word: "Yes, build the host". The rules, the form of an entry, the choices and the limits are in [host.md](host.md).

**What is there.** `tinderbox.host`: `Host` (`opening`, `submit`, `turns`, `receive`, `records`; the first and the third were `openings` and `enabled` until the fillers were built), and `hop` and `run` for fillers that are functions. `examples/returns-desk/desk.py` puts the log and the host together: five roles on one host, a log in a file. The charter and the protocol document there are copied from flint-lang at `0955ceb`.

**The step's test, run.** The returns desk runs in a process with two returns. The process is killed after its fourth message. A new process, with the log and nothing else, ends both returns: it begins none again, and each of the eight messages is in the log once as sent and once as received. A third process finds nothing to do.

**Also run.** 18 tests of the rules HOST-1 to HOST-17. Among them: two hosts with a log each, and the messages carried between them by hand, end with exactly the records that one host with every role has; a message that arrives before the one it reads from; a host that starts with a role more than before delivers what was waiting for that role; a log with two values for one parameter is refused. 65 tests in all, about 7 seconds. Pyright finds nothing. Two deliberate breaks of the host each fail tests (no delivery at the start: 1; one record for every role: 11).

**The main choice: one record for each role, also on one host.** flint-lang lets a caller keep the messages of several agents in one record, and says that this is not those agents with a record each: a role can send earlier there (the note of its section 9.3). Claude chose a record for each role, so that a role gets the same answers wherever it runs. The cost is two entries for a message between two roles of one host. It is Richard's to reverse; a host with one record is less code.

**What the peer model showed here.** No role's record alone says that a return is done, but for the customer's: the others have not seen each value. So "done" is not the host's answer. The example asks it of the log.

**Three open points that the build touched.** The entry (point 3) is settled as a choice. An append that depends on the end of the log is not added (see "The log, built"): the host checks the offset of each append and stops when another writer has the log, which finds a second writer and does not prevent one. The dependency on flint-lang is not declared in `pyproject.toml`, because the name `flint` on a package index is not ours; it is installed from its checkout.

**For flint-lang, not done there.** The host finds the record of a message by the values of its entry keys, in normal form, and makes that from three functions of the reference that the specification does not name. One function there, "the enactment of this message", would be the cleaner seam (tripwire 7 of this project: it would be a change in flint-lang, so it is raised and not made).

**Lines.** Source 518 (`host`), the example 178, tests 568, `host.md` 119. Changed: `tests/test_pieces.py` by one line. Nothing removed.

## The fillers, in part (2026-12-02)

On Richard's word: "Yes, the fillers". The form of a turn, the rules of a person's form and what he asked for after are in [fillers.md](fillers.md).

**Two questions were put to him before anything was built.**

| Question | His answer |
|---|---|
| What is a filler handed for one enactment, beside its message templates? | "Its role's record" (of three options). |
| How does the language-model filler reach a model? | First "I don't understand the question"; put again as three steps (make the request, call the model, read the answer), with the question whether the call is in Tinderbox or a function that is given: "Plug it in". |

**What is there.** The host hands a filler a turn: the templates and the record of the role, for one enactment (`Host.turns`, `Host.opening`). `tinderbox.fillers` has a person's form: a turn as HTML, and the post as a transaction. `examples/returns-desk/counter.py` serves the desk with one role at a web page.

**Run.** 74 tests in all, about 7 seconds; pyright finds nothing. The example is run over HTTP: a person approves and refunds a return while functions fill the other roles; a wrong amount comes back as the engine's answer and nothing is written.

**What changed while it was built: Tinderbox is an agent harness.** Claude had written a language-model filler that makes one request for a turn and reads one answer, with the call of the model as a function. Richard, while it was being tested:

- "I chose the function abstraction because that's what it should be at the seam, but I do want LLM provider plugins too. OpenAI compatibility is standard (vLLM, SGLang, llama.cpp, etc.). The reason I want this is because for logic agents we can have /v1/systemone models (I'm running vllm-sr/d3 and kev on dev-1.local) as well as a Rete engine if we choose. However, the two-step dispatch with constrained decode is mandatory, so Tinderbox will also need to own the agent loop."
- "Tinderbox is essentially still an agent harness"

This reverses two things that Claude had proposed on 2026-12-01 and that this note recorded as proposed: that the agent runtime is not ours, and that a role filler is only an adapter. They are corrected above, each with a dated line. What stands: the call of a model is a function at the seam; a filler proposes and the engine decides.

The filler with one request is not in the repository. It is not what he asked for: it has no loop, and its one answer is not the final turn of an agent that worked. What the two steps are in the platform, and what is not designed here, is in [fillers.md](fillers.md).

**Lines.** Source: `fillers` 248 added; in the host 51 added and 31 removed, for the turn. The example `counter.py` 162. Tests 428 (`tests/fillers`), and `tests/host` changed for the two renamed functions. `fillers.md` 116.

## Dispatch by the log, built (2026-12-02)

After the fillers, Richard and Claude talked through the seam; [fillers.md](fillers.md) has his words. What was settled:

| Subject | Settled as |
|---|---|
| The seam | A function: a turn in, a filled template out. "From the outside though, you're still expecting a filled template." |
| Work and decide | Inside the handler that a language model drives, and inside no other. It is there "to remove the freedom from the model to return a response in prose which doesn't move the protocol forward". Tools read and do not write, "so that everything goes via the log". |
| A decision model | It "can only choose", so the values that it supplies are enumerations, which the ontology defines, in the shape of the platform's ontology. |
| When a role is asked | "Yes, event-driven, not polled." And, to "Build the log-driven dispatch next?": "Yes, build it". |
| Whether dispatch may hold a role back | No. He leaned to "the protocol author's problem", and then: "If that's the rule, then yes." |

**What is there.** `tinderbox.host.Dispatcher`: it reads the log that its host writes, and asks the filler of a role when an entry changes the record of the role and the role has a message enabled. `Host.turn` gives the turn of one enactment. `hop` and `run`, which asked every filler in a loop until none moved, are removed; the two examples use the dispatcher.

**Run.** 85 tests in all, about 9 seconds; pyright finds nothing. Twelve tests of the rules DISP-1 to DISP-12 ([host.md](host.md)). Among them: a role whose protocol lets it ping without end is asked after each of its own pings, eight times in the test and it would go on; a new dispatcher on a log that a process left in the middle asks first the roles that were waiting; a filler that gives nothing is asked once. The test that kills a process and starts another still passes. Two deliberate breaks each fail one test (asking at every entry with no memory of the last ask; not asking a role after its own message).

**Looked up on the way, at Richard's word.** "System One" decision models and the API `/v1/systemone`, by a web search and from the documentation of llama.cpp's server on his machine, which he gave leave to inspect; one request to a decision model there. What was learned is in [fillers.md](fillers.md).

**Lines.** `dispatch.py` 158 added; `drive.py` 58 removed; `Host.turn` added to the host. Tests: `test_dispatch.py` 266 added, and the test of `run` removed from `test_host.py`.

**Not built:** the handler that a language model drives, with its provider for an endpoint that speaks OpenAI's chat completions; the handler for a decision model; a limit of rate or of cost for dispatch.

## The agent harness, built twice (2026-12-02)

Richard asked "Okay, what's next?". Claude answered with the rest of step 4 and a table of the choices that it would make for what [fillers.md](fillers.md) listed as not designed. His answer: "Yes, build it". While it was being built he gave an endpoint of his for testing by hand.

**The first build, which he did not want.** The standard library only; `agent(...)` as a function of nested functions; the prompts written inline; a piece `tinderbox.providers` with a function for chat completions. It ran: 106 tests, and four returns against his model. Asked whether to commit it: "No, don't commit." And:

| Subject | His words |
|---|---|
| Dependencies | "Unlike the pure engine which serves as a reference implementation and I wanted to limit external dependencies, that is not a constraint for this project. FastAPI, Pydantic, Pydantic AI are all on the table." |
| The prompts | "Our `agent.py` makes too many assumptions about the prompts which are assembled inline, I can no control over that without editing the sources." |
| The structure | "It's all nested functions and not really OO, so before we get too deep into the project, I'd prefer a more object oriented structure using familiar tools where appropriate (including not inventing our own OpenAI compatible provider, unless absolutely required)." |
| Coroutines | "I would also lean toward async as first class (it's easier to call synchronous functions from coroutines, but the reverse isn't true)" |

The limit on dependencies was Claude's, carried over from flint-lang without his word. Principle 10 is changed, and principle 5, which still said that a filler is never handed a record.

**The second build.**

| Piece | What |
|---|---|
| `tinderbox.fillers.AgentFiller` | A class on Pydantic AI: two runs, work and decide. Pydantic AI has the loop, the tools, the retries, the limits and the model; the class adds the turn as a prompt, flint-lang's schema as the output of the decision, the engine as the judge, and the tools closed while the model decides. Each step is a method that a subclass can change. |
| `tinderbox.fillers.Prompts` | Six Jinja templates in a folder, each with a method. A deployment replaces a text, a folder or a method. |
| `tinderbox.providers` | Removed. The model is Pydantic AI's, for an endpoint that speaks chat completions or for any other. |
| `Dispatcher.run` | A coroutine. A filler is a coroutine function or a plain one (DISP-14). A turn that failed is reported with the ask (DISP-13). |
| `examples/returns-desk/agent_desk.py` | The returns desk with a model at support and two tools. |

**Run.** 100 tests in all, about 10 seconds; pyright finds nothing. Thirteen tests of AGENT-1 to AGENT-13, one of them over HTTP to a server on the same machine; DISP-13 and DISP-14. Eight deliberate breaks each fail a test. By hand, against a model at Richard's endpoint: four returns ended and no turn failed ([fillers.md](fillers.md) has the run and what it showed). The numbers are of that build; the next section changed DISP-13 and AGENT-13.

**Dependencies.** `pydantic-ai-slim[openai]` (MIT) and `jinja2` (BSD); for the tests `pytest-asyncio`. None is GPL.

**Not built:** the handler for a decision model, for which Pydantic AI has a model of `/v1/systemone`; the receipt that says which model decided; a server of coroutines for the example with a person.

## Retry and escalation, built (2026-12-02)

After the second build Claude asked whether a turn should fail when a limit leaves the model with nothing read. The talk that followed, in his words:

| Subject | His words |
|---|---|
| Limits | "that threw me because I run my own inference so usage is unbounded at that level. Anyway, what's the recovery for protocols which failed due to limits?" |
| Two kinds | "We should have transient failures and permanent failures. Transient should be retried under some policy. Permanent should escalate somehow to an operator. Setting limits, is that transient or permanent?" |
| A limit that trips | Claude answered "permanent", because the same turn would trip it again. He: "Why? LLMs are not deterministic". He was right, and Claude's own two runs showed it: the same turn at temperature 0 once gave a reply of seventy tool calls and once did not. So a failure that went through the model is transient. |
| The build | "Okay, build the retry policy and the escalation" |

**What is there.**

| Piece | What |
|---|---|
| `tinderbox.host.RetryPolicy` | Which classes of error are transient and which permanent; how often a turn is asked, and how long each wait is. |
| `Dispatcher(policy=, escalate=)` | A transient failure is asked again, later each time. A permanent one, and a transient one that the policy gave up, is parked: the host writes an entry, and `escalate` is called. `parked()` lists the parked turns; `release(...)` has one asked again. `run` does not end while a turn waits. |
| `tinderbox.fillers.TRANSIENT`, `PERMANENT` | The errors of the agent harness by kind, for the deployment to hand to the policy. |
| `AgentFiller.work` | A limit that stops the model before it has read or said anything is a failed turn. At any other limit the model still decides on what it has. |

**Run.** 111 tests in all, about 10 seconds; pyright finds nothing. DISP-13 and DISP-15 to DISP-22, HOST-18 and HOST-19, AGENT-4, AGENT-13 and AGENT-14 ([host.md](host.md), [fillers.md](fillers.md)). Twenty-one deliberate breaks each fail a test. By hand: an endpoint that is not there was asked and parked; the process was started again and the turn was still parked; with the endpoint there and `--release`, the return went to its end. A path that Richard's endpoint does not have was parked at the first ask.

**In the log, at his word.** Claude first kept a parked turn in the dispatcher, and asked: "Should a parked turn also be written to the log?" His answer: "Write it to the log". So a parked turn and its release are entries of a second form, `host.turn/1`, which the host writes; a new dispatcher does not ask a parked turn, and tells the operator of it again.

**Choices that Claude made, his to change.** A turn that waits to be asked again is not in the log. The operator is told by a function that the deployment gives, at least once. The policy has no library behind it.

**Not built:** a release from outside the process of the host; an entry for a failure that is asked again.

## The decision filler, built (2026-12-02)

On Richard's word: "Build the decision-model handler".

**What is there.**

| Piece | What |
|---|---|
| `tinderbox.fillers.DecisionFiller` | A class on Pydantic AI's `DecisionModel`: one request for a turn, which asks which message and each value of each message; the picked message is sent with its picked values. The values are enumerations and Booleans, and a role that supplies anything else is refused when the filler is made. A threshold makes a pick of too little probability `Unsure`. |
| `ontology=` | The platform's ontology shape: `enumerations`, each value with a description. An enumeration describes a value of the protocol when it has exactly its values. |
| `tinderbox.fillers.ModelFiller` | The base of the two fillers that a model drives; `model.py` also has their errors and the two lists by kind. `Undecided` is permanent. |
| Three templates | `state`, `choose` and `value`, replaced as the others are. |
| `examples/triage/` | A charter that a decision model can fill, its ontology, and five tickets. |

**Run.** 122 tests in all, about 10 seconds; pyright finds nothing. Eleven tests of DEC-1 to DEC-11 ([fillers.md](fillers.md)), one of them over HTTP to a server on the same machine. Eleven deliberate breaks each fail a test. By hand, against Richard's decision model: five tickets sorted in 4 seconds, each to a queue or a reason that fits; with a threshold of 0.9, three of the five were parked.

**Found on the way.** Pydantic AI maps an agent's output type onto a decision model's questions by itself. It refused the JSON Schema of a transaction, so the filler calls the model's `decide` and writes the questions from templates.

**An idea of his, the same day, not acted on.** "Wild idea: use Pydantic + python's `Protocol` to describe a Fint protocol entirely in python using python's type system and annotations. Add this as `pydantic-ai-protocols` to the pydantic ecosystem runnable by the engine." Claude's first remark: with each message a Pydantic model, Pydantic AI's own mapping would serve a language model and a decision model alike, and both fillers would be smaller.

**Not built:** a value on a scale; a function that supplies what a model cannot choose; the receipt with the probabilities.

## The knowledge base, built (2026-12-02)

Richard asked to see the shape first. The talk changed it more than once, and what was built is what he settled; [knowledge.md](knowledge.md) has his words beside each point.

| Claude proposed | He said, and what was built |
|---|---|
| Triples with a kind on each value, then "SPO, not EAV" | "EAV + link table?" Entities, attributes and links: Claude's verdict for it, and his "Agreed" to its one price, a set of plain values. |
| An argument from what SQLite does with one untyped column | "I don't want to assume that SQLite will be running in production for all users." A store port, with a column of its own type for text and for numbers. |
| A log of its own, the file a projection of it | "Why does the knowledge base need a log? [...] are we inventing a WAL?" Then: "it's a source of truth question. I don't think the knowledge base should know or care". No log. |
| Values with no ontology | "given an ontology, let me read and write entities and their relationships without having to project the ontology into DDL statements and a fixed table-per-type schema. That's really all it should know." The ontology is the schema. |
| The gate inside it | In front of it, a piece of its own. Each of the log, the access rules and the knowledge base is "cleanly replaceable by a different store without interfering with the other two", each in its own file: "That's good hygiene. It'll keep us honest." |
| A search of whole words | "What about ngram tokenizers [...]? I'd avoid stemming or anything language specific". By trigrams, folded by us. |
| Conditions as a list of our own | "If there's an off-the-shelf PostgREST library we can use, wouldn't that make more sense instead of inventing our own?" None was found for Python; the platform's parser came over at his word. |

Also his, the same day: "multi-tenancy is not a requirement for Tinderbox" (recorded above, under "A tenant is a directory").

**What is there.** The piece `tinderbox.knowledge`: `Ontology` in the platform's shape; `KnowledgeBase` with `put`, `patch`, `delete`, `get`, `find`, `link`, `unlink`, `links`, `neighbours`, `search` and `apply`, a batch that is made whole or not at all; the `Store` port and `SqliteStore` with three tables and a trigram index, in a file of its own; the platform's PostgREST parser and what a parsed query means for an ontology; `api.create_app(view)` on FastAPI.

**Run.** 165 tests in all, about 11 seconds; pyright finds nothing. 43 of them are the knowledge base's: ONT-1 to 4, KB-1 to 9, FIND-1 to 8, SEARCH-1 to 6, STORE-1 to 8 and REST-1 to 8. Eighteen deliberate breaks each fail a test. No model and no network is used.

**Lines.** Source 1,590 in nine files, of which the parser that came over is 350. Tests 762 in five files. `knowledge.md` 205.

**Dependencies.** `fastapi` (MIT) and `pydantic` (MIT), which Pydantic AI already brought; `httpx` (BSD) for the tests.

**Not built:** the gate (built later the same day, below); the bridge from the host's log; a second store; a history. The agent harness's tools do not read the knowledge base yet: nothing puts the two together.

## The gate, built (2026-12-02)

On Richard's word: "Build the gate". What he settled in the talk before is in [gate.md](gate.md), with his words: a role of a protocol is the role of the gate, a scope is `noun:verb`, the gate knows no principal, and it is not a general system of access rules.

**What is there.** The piece `tinderbox.gate`: `Scopes`, which answer whether a verb may be done to a noun; `Gate`, with the roles of the protocols in force and the scopes granted to each; the `GrantStore` port and `SqliteGrantStore`, one table in a file of its own; and `Gated`, a knowledge base behind some scopes, with the same methods.

**Tripwire 2, answered no.** `Gated` stands in front of another piece and imports nothing of it. It reads the form of the knowledge base's data and nothing else, which is what was said when the shape was shown: "`KnowledgeBase` satisfies it, and so does `Gated` in the gate piece, without either importing the other". The price is in [gate.md](gate.md): its methods are typed `Any` where a value passes through.

**Run.** 190 tests in all, about 11 seconds; pyright finds nothing. 25 of them are the gate's: SCOPE-1 to 3, GATE-1 to 7, GRANT-1 to 5 and VIEW-1 to 9. Of 26 deliberate breaks, 24 each failed a test; one changed nothing that can be seen (the same grant written over itself); one passed, and its rule got an assertion that now fails for it. No model and no network is used.

**Lines.** Source 549 in six files. Tests 568 in six files. `gate.md` 144.

**Dependencies.** None new: flint-lang, for the roles of a protocol.

**Not built:** access to one's own data (parked by Richard); a principal, a sign-in, or keys (the outer layer's); the host's use of the same form; an HTTP surface or a command line for grants; a scope for one property. The fillers' tools still do not read the knowledge base. (The principals, the sign-in, and grants over HTTP and from a shell came later the same day, with the knowledge server, below. `Gated` moved out of the piece then.)

## The knowledge server, built (2026-12-02)

Richard asked how to make "a stand-alone knowledge database, where the ontology is loaded into it and persists, has the auth layer in front of it and presents a REST endpoint for its surface", and the talk settled its shape; [server.md](server.md) has his words. Then: "Okay, build it".

| Claude proposed or had built | He said, and what was built |
|---|---|
| `Gated` inside the gate piece, reading the knowledge base's data by the names of its members | "`GatedKnowledge` must combine `Gate` and `Knowledge` somehow, so a fourth thing". It is in a service now, with real types, and the gate piece names nothing of the knowledge base. Claude's version kept "no piece imports another" in letter only. |
| One class for the server, with FastAPI's `Depends` on its methods | "a service component which does the combining but knows nothing about HTTP, and [...] a thin HTTP layer which uses FastAPI's DI [...] Again, two layers. Separate concerns. Wiring it all together can happen in `lifespan`". Two packages. |
| The knowledge piece's own app, with a `view` to fill in | "I would move it out completely. It is insufficient as an HTTP layer because it is insecure". Deleted; the routes are in the surface, each behind a token. |
| Tokens as random text looked up in a store, and a JSON sign-in, because no JWT package was installed | "FastAPI has building blocks for all this", with its guide to OAuth2 with a password and JWT. Built again on `OAuth2PasswordBearer`, `OAuth2PasswordRequestForm`, PyJWT and pwdlib. |

**Tripwire 2, restated.** Three kinds of package: a piece imports no other package of Tinderbox and has a store of its own; a service combines pieces, keeps no store and knows no HTTP; a surface carries a service to its callers and decides nothing. Nothing imports upward. `PRINCIPLES.md` (still proposed) and `tests/test_pieces.py` say so.

**What is there.**

| Package | Kind | What |
|---|---|---|
| `tinderbox.knowledge` | Piece | Changed: the ontology is kept in the store, `KnowledgeBase(store)` has it, and `replace` changes it when what is there fits. Its HTTP module is gone. |
| `tinderbox.gate` | Piece | Changed: it keeps the roles of the protocols it loaded. Its view is gone. |
| `tinderbox.identity` | Piece, new | Principals with a key kept as its Argon2 hash, the roles of each, and tokens as JWTs for one role. |
| `tinderbox.service` | Service, new | `KnowledgeService`, `GatedKnowledge`, the administration behind three nouns of its own, a deployment in a directory, and the operator's commands. |
| `tinderbox.rest` | Surface, new | The dependencies, three routers, the errors, the app with its lifespan, and `python -m tinderbox.rest`. |

**Run.** 219 tests in all, about 15 seconds; pyright finds nothing. 94 of them are these five packages': 39 the knowledge base's, 17 the gate's, 10 identity's, 16 the service's, 12 the surface's. Of 56 deliberate breaks, 55 each failed a test; one passed (a token of ours that lacks a claim), and its rule got an assertion that now fails for it. By hand: a deployment made from the shell, served by uvicorn on a local port, signed in to with OAuth2's form, written to and searched; no token is 401. No model and no network is used by a test.

**Lines.** Against the commit before: 3,454 added and 778 removed in 54 files. Source 1,740 added and 282 removed; tests 1,334 and 365; documents and settings 380 and 131. `server.md` 219, `identity.md` 73.

**Dependencies, new:** `pyjwt` (MIT), `pwdlib` with `argon2-cffi` (MIT), `python-multipart` (Apache-2.0), `uvicorn` (BSD-3-Clause). They are the ones that FastAPI's guide names, and one to serve with.

**Not built:** access to one's own data (parked by Richard); the host's use of any of this; a filler's tools reading through the service; HTTPS; a list of who did what; a second store.

## The kernel, built (2026-12-02)

Richard's intent asks that a missing feature be "easy to add" as a plugin, "see Cordis from DeepSeek". Claude showed a shape with three points for him to decide; he answered: "Yes, build it, but can we have YAML for the config? I actually have a real example. I have the DeepSeek harness installed. There's a Cordis patch file in ~/.dsh/profiles/superagent/".

**What was read there.** A root `cordis.yml` that is an empty list, and a `cordis.patch.yml` beside it: a YAML list of entries, each an `id`, sometimes a `name`, and a `config`. An entry of the patch with a known id changes that entry's settings; one with a `name` adds a plugin. A secret is not in the file: a setting names the variable that has it. The deployment file here has that form.

**What is there.** The piece `tinderbox.kernel`: `Plugin` with `needs`, `provides`, settings of its own and `mount`; `Context`, through which a plugin gets, provides, enters, defers and spawns, all undone at unmount; `Kernel`, which finds the order before mounting and unmounts in the reverse; the YAML deployment file with patches by id; `python -m tinderbox.kernel plan` and `run`. Beside the service and the surface, the plugins `knowledge-server`, `rest` and `webserver`, found by entry points. `RestApp` lets a plugin add routes. `examples/knowledge-server/` has a deployment with a plugin of its own.

**The three points.** His "Yes, build it" is taken for the two that were recommended: no piece imports the kernel, and the kernel is ours, with entry points, not `pluggy`. The third is not built: a step in the host before a message is sent or received, which signing needs, could refuse a message on receipt, and waits for his word.

**Run.** 238 tests in all, about 16 seconds; pyright finds nothing. 19 are new: KERNEL-1 to 8, CONFIG-1 to 7 and PLUGIN-1 to 4, two of which serve over a real local port. Of 35 deliberate breaks, 33 each failed a test at once and two passed; each of the two got an assertion that now fails for it. Two more breaks were not run at first because they made the run hang.

**The grace, the same day.** Richard asked of those two: "Should I be worried? Why are they hanging? Are they just slow or is this a deadlock?" Neither was a fault: each break took out the line that ends something. But the real kernel did wait for ever for a task whose `stop` did not end it, and uvicorn waits without limit for an open request. His word: "Do that". Unmounting now gives a task ten seconds, `grace`, to end when it is asked, then cancels it, and leaves one that will not be cancelled; the web server hands the same time to uvicorn. Eight more breaks, each of which now fails a test and none of which hangs; one needed an assertion first. He also asked whether `pluggy` has what is wanted: it has hooks, and no services, no order by need, no undo and nothing for coroutines (read from version 1.7.0 as installed), so the kernel stays.

**Dependencies, new:** `pyyaml` (MIT).

**Not built:** plugins for the log, the host and the fillers; the host's step before send and receive; replacing a plugin while the kernel runs; bundles of entries that a package brings; any of the extensions that he named.

## The knowledge tools, built (2026-12-03)

Asked what is next, Claude put first the step that joins the two halves, and Richard said: "Yes, the tools".

**What is there.** `tinderbox.tools`, a second surface over the knowledge service: `KnowledgeTools`, a toolset of Pydantic AI with five tools that read (`types`, `get`, `find`, `search`, `neighbours`). A call is made as the role of the turn, and the scopes of that role are asked at each call. What may not be read is told to the model as a failed call; a query that does not fit is tried again. `examples/returns-desk/agent_desk.py --knowledge DIR` has the model at support read the shop's knowledge base in place of two functions. [tools.md](tools.md) has the rules.

**Run.** 246 tests in all, about 17 seconds; pyright finds nothing. 8 are new, TOOL-1 to 8, one of them through the agent harness. Of 16 deliberate breaks, 13 each failed a test at once; three passed, and each got an assertion that now fails for it. By hand against a model: four returns, each ended, 25 tool calls, the model called `knowledge_types` first and escalated the one refund over 200.00.

**Not built:** a tool that writes, on purpose; access to one's own data; a plugin for the tools, since the host side is not mountable; the bridge.

**Later the same day:** the plugin for the tools is built, with the runtime; see the next section.

## The runtime, built (2026-12-03)

Asked what is next after the tools, Claude put first a service over the log, the host and the fillers, with plugins: the protocol side was the one part that the kernel could not mount. Richard: "Show the shape", and then: "Build it".

**What is there.** `tinderbox.runtime`, the second service: `Runtime` makes the host on a log with every role of each protocol, gives a role its filler (`fill`), and runs the dispatcher until it is stopped; `Toolsets` is where tools are offered to roles. It changes none of the three pieces that it puts together, and keeps no store. As plugins: `sqlite-log`, `runtime`, and a filler for a role as `function`, `agent` or `decision`, each a `RoleFiller` with one step; `knowledge-tools`, in `tinderbox.tools`, offers the knowledge tools to roles. `python -m tinderbox.runtime parked` and `release` are the operator's, for a deployment that does not run. `examples/returns-desk/tinderbox.yml` is the returns desk as a deployment file, with `deployment.py` for the plugin that begins the returns. [runtime.md](runtime.md) has the rules.

**What changed in the kernel.** The tasks of every plugin end before any plugin is unmounted; before, each ended with its own plugin, and a filler's plugin was unmounted while the dispatcher still ran. That one was in the shape he saw. Three more came out of the build: `ctx.ready`, called when every plugin is mounted and before any task starts; the settings type of a plugin is read through a base class; `member("module:name")` for a setting that names a function, and `run` writes what the plugins log. [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md) has them under "Changed on 2026-12-03".

**What differs from the shape that he saw.** An agent is made once, when every plugin is mounted, with the tools that were offered to its role by then; the shape said that the tools are read at each turn. The prompts tell a model whether it has tools, which is fixed when the filler is made, and nothing is offered after the start. The order of the entries still does not matter, and that is what `ctx.ready` is for. The other differences are additions: the operator's two commands, the check of the tools' roles against the gate at mount, and the log lines of `run`. [runtime.md](runtime.md) lists each with its reason.

**Stopping.** A stop waits for an ask that is open and cuts a wait. Under the kernel an open ask has the grace and is then cancelled; a cancelled ask wrote nothing and is made again at the next start.

**Run.** 268 tests in all, about 18 seconds; pyright finds nothing. 22 are new: RUNTIME-1 to 10, OFFER-1, ROLE-1 to 8, TOOL-9 and 10, and KERNEL-9. Of 72 deliberate breaks, 67 each failed a test at once. Three failed only at the time limit of the script, because a test waited with no bound; each of those waits has a bound now, and the three fail in seconds. Two passed: one got an assertion that now fails for it, and the other showed a line that did nothing, which is removed. By hand against a model, from the deployment file: four returns, each ended, and the run ended by itself; 40 requests to the model; the worn item rejected, and the one refund over 200.00 escalated to finance.

**Asked by Richard while it was built,** of the log: where a reader's position is kept ("I'm thinking of Kafka-style commits. Client side? If so where is cursor state stored?"), and whether a restart reads from the beginning. Answered, nothing changed: the log has no commit and knows no reader; the host reads from offset 0 at each start and the dispatcher asks by the state of the records, so neither keeps a position. Measured by hand that day: a host starts on 9,336 entries, a thousand finished returns, in 0.45 seconds. The first reader that needs a kept position is the bridge; where it is kept is part of the bridge's design and is not decided.

**Said by Richard the same day, of where a position is kept.** Claude had set his suggestion, consumers registered in the log as in Confluent's REST API, which the platform borrowed, against a position kept by each consumer in its own store. His answer: "I actually like your idea that each store keeps its own offset and the log knows nothing about it. As long as it can map onto Kafka I'm happy." And what he needs of it: "At least once is assumed. I just don't want full scans on startup. I'd like to have many millions of records. This is an append only system where the log is the source of truth. Full retention, no compaction." It maps onto Kafka as it is: a consumer there is assigned the partition and seeks to an offset that it kept itself, with no group and no commit; committing as well stays possible. He also corrected one of Claude's arguments: a position that is restored apart from its data is a problem only for a client that cannot say "earliest", "latest" or "from offset X", and every read of this log names its offset. Nothing is built. What follows from "no full scans" is not in the bridge: the reader that scans at each start is the host, which folds the log from offset 0 and keeps every record in memory. It needs a store of its records with an offset of its own. Richard, when that was put to him: "we can't have them accumulate in memory, and putting them on disk doesn't change the semantics. It's something we should have done anyway." He also found the name confusing: "a store of records" sounds like the log, "which is a sequence of records". Here an entry is what the log holds, and a record is flint-lang's word for the state of one role in one enactment; the store needs a name that does not blur the two. Not built, and not shaped yet.

**The host's state store, sketched the same day** (Richard: "Okay, so we're back at CQRS split. I'm good with that. Read model is moving from in-memory to a store on the host. Sketch it out."). Not built. As sketched: a port `StateStore` in the host piece, with the dictionaries of today as `MemoryState` and one SQLite table as `SqliteState`; a row for each role in each enactment, with that role's record replaced whole at each write, whether the role can send now, and a parked turn; the store's own position, the offset of the next entry with the digest of the one before. The host reads a row by key and writes once for each call, after its appends, so a start folds only the tail and a crash at any point comes out as an unbroken run. A store that does not fit the log is refused and not rebuilt: it would mean that the log lost entries. Before the sketch he asked whether a role that sends from two copies of its record is detected: with the record on the server the second message is `refused` at once; with a copy in each tab both are accepted, and the `conflict` shows only where the two messages meet. So the server holding the record is how flint-lang's "the agent sends from one copy" is kept.

**It is a plugin, at his word.** Claude sketched a plugin `sqlite-state` that provides the store, then proposed a setting of the `runtime` entry in its place, since nothing but the host needs the store. Richard: "Hey, no I think it should be a plugin ... Please make it one." And of the kernel: "this plugin system is what we had the whole complex manifest-driven control plane doing in `flint-platform` and boy, this is so much nicer. It makes the thing completely customizable. Like a toolkit you can shape to your needs." So a part that a deployment could swap is a plugin that provides a service, also when one plugin needs it.

**Lines.** Source: 782 new in `tinderbox.runtime` and the tools' plugin, and 110 added and 43 removed in the kernel and `tinderbox.tools`. Tests: 1,161 new and 182 added, 9 removed. The example: 183 new. Documents: `runtime.md` 193 new, and about 130 added and 40 removed in the others.

**Not built:** an HTTP surface for the runtime, and with it a person at a form and the release of a parked turn while the deployment runs; two versions of one protocol side by side; transport between two hosts; the host's step before send and receive; the bridge.

## The host's state store, built (2026-12-03)

Richard, after the sketch and the question of the plugin: "Build it". What he said on the way is in the section above: no full scans at a start, many millions of records, the log as the source of truth; each store keeps its own offset and the log knows nothing of it; the read model moves from memory to a store on the host; it is a plugin.

**What is there.** In the host piece: the port `StateStore`, a `Row` for each role in each enactment (its record put whole in the place of the one before, whether the role can send, a parked turn), and a `Mark` (the offset of the next entry, a digest of the entry before it, the roles, and from where a send is still owed to its receiver). `MemoryState` is what a host with no state has, and is the host of before. `SqliteState` is one table in a file of its own, not synced. The host reads a row by its key and writes once for each call, after the entries of the call; a start reads from the log what it has got since the mark and then offers the sends that are owed. A state that is not of this log and these roles is `StateDoesNotFit`, and is not made again. `host.record` reads one record; `turns` reads the rows in which a role can send. As plugins: `sqlite-state` and `memory-state` provide `StateStore`, and `runtime` needs it; the operator's commands take `--state`. [host.md](host.md), "The state", has the rules.

**What differs from the sketch.** Three things, each found while building. A state is of a log and of a set of roles, so the mark names the roles: the tests of the host make a second host with other roles on the same log, and its rows are others. The mark has one number more, `delivered`: a host that stopped between a send and its delivery, or in the middle of a start that is written in steps, owes the delivery, and one number for the place in the log could not say that. And the port's `open` is `open_rows`, since the SQLite store has `open(path)`.

**Run.** 326 tests in all, about 22 seconds; pyright finds nothing. 58 are new or run a second time: STATE-1 to 6 on each store, HOST-20 to 24 with DISP-23, ROLE-9, and each rule of the host and of dispatch on both stores. One test kills a run before each of its entries and before each write of its state, and compares the rows with an unbroken run. Of 47 deliberate breaks, 45 each failed a test at once; two passed, and each got an assertion that now fails for it. A test of the SQLite store found a fault before any break did: a file that is no database gave the database's error and not `NotAState`.

**Measured by hand,** a thousand returns to their end, 9,336 entries: a start on a state file reads one entry and takes 0.17 ms, where a start with the records in memory takes 834 ms; the run costs 157 µs an entry with the state file and 140 µs without; a state made again from the log takes 0.90 s, about 96 µs an entry. A start in memory was 0.45 s before: a row now says whether its role can send, and the engine is asked that at each write. No run against a model: nothing here is on the model's side, and TOOL-10 runs the example deployment with its state file.

**Lines.** Source: 337 new in the host piece, about 220 added and 100 removed in `host.py`, and about 70 added in the runtime's plugins and commands. Tests: 577 new, and about 130 added to the tests of the host and of the runtime. Documents: about 120 added.

**Said by Richard while it was built, of the kernel:** "it combines the fleet resource manifests with a service locator and you can even model ontology/schema migrations on it (forward and backward)." Claude noted that a plugin's undo runs at every stop, not only when a plugin is taken out of a deployment. His answer: "runtime state undo only, backward migration is git style forward commit. Different model, so not at unload time." Put on the back burner by him. Claude's thought, for when it comes up: a durable list of the steps that were applied, kept in the log; a second life cycle beside `mount`, with each step a forward one; and a command that applies it, not `run`.

**Not built:** a store for the state that is not SQLite; rows kept in memory between calls; dropping the row of a finished enactment; the position of the knowledge base's projection, which belongs to the bridge.

## The runtime over HTTP, built (2026-12-03)

Asked what is next, Claude put first a way in for a person: the runtime had none, and a parked turn could be released only while the deployment was stopped. Richard: "Show the shape", and then: "Build it". He had come to it from the other side the same day: a person in a browser moving an enactment forward, the state carried to the browser and back, and whether a second tab is detected ("so one of them gets a 409?"). With the record on the server it is: the engine refuses the second message at once.

**What is there.** In the runtime service: `Runtime.acting(role)` gives the runtime as one role acts in it (its turns, the turn that begins an enactment, its record of one, and `submit`, whose entry says who sent the message), and `Runtime.operating(role)` gives the parked turns and the release of one, for a role that the deployment names as an operator. In the HTTP surface: `GET /turns`, `GET /opening`, `GET /record`, `POST /messages`, `GET /parked`, `POST /parked/release`, each behind a token for one role. The engine's word is the status: 201 for `accepted`, 200 for `duplicate`, 409 for `refused` and `conflict`, 422 for `malformed`. [runtime.md](runtime.md), "Somebody from outside", has the rules.

**The app does not belong to the knowledge service any more.** `rest` provides an app with sign-in and no other route, and needs an `Identity`; `knowledge-routes` and `runtime-routes` each add their routes and share the service that they are over. `Identity` is a service of the kernel: `knowledge-server` provides the one of its directory, and the plugin `identity` one from a directory of its own, which `python -m tinderbox.identity` makes and keeps. The scopes of a role moved from `GET /me` to `GET /scopes`, a knowledge route.

**Open point 6, answered by Claude, for Richard to overrule:** a token for a role is the right to act as that role, and no scope is asked. It follows his "Why can't they just mean the same thing?" of the gate. The operators are named on the `runtime` entry, since the runtime has no gate.

**Run.** 340 tests in all, about 23 seconds; pyright finds nothing. 14 are new: ACT-1 to 5, TURN-1 to 7, ID-8 and 9. Of 48 deliberate breaks, 44 each failed a test at once; four passed, and each got an assertion or a test that now fails for it. By hand under the real web server, with `examples/returns-desk/person.yml`: an approval was 201, the same again 200, a rejection after it 409, and the functions carried the return on to support's next turn.

**Lines.** Source: about 700 added and 70 removed. Tests: about 570 added. The example: 49.

**Not built:** a page for a person, which needs a session; scopes on the runtime's routes; the limit of `GET /turns` asked of the state store.

**Said by Richard when it was built,** of the commands and of where this leads: "For the CLI commands, let's use `Typer`. We're going modern Python, are all in on Pydantic, so we might as well be kool kids compliant there too. It reads nicer too. I'd like to have a `tb` CLI eventually too for operations that we can extend easily. This would talk to the REST endpoint though, so the REST surface starts shaping into a control plane. So `tb serve` and `tb auth login` which stores a token. The usual kubernetes style patterns." The commands are moved to Typer in the next section. `tb` is not built.

## The commands on Typer (2026-12-03)

Richard: "For the CLI commands, let's use `Typer`." Done the same day for the six packages that are run from a shell: the log, the kernel, identity, the knowledge service, the runtime, and the short way to serve a knowledge directory. Each `__main__.py` is a Typer app, one function for each command; `main(arguments)` gives the code that the shell gets, as before, so the tests of the commands are the tests of before. Each command, its arguments and its options are the ones of before.

**What changed for a caller.** The help is Typer's. A command that is written wrong is said in Typer's words and ends with 2. What a command refuses is one line on the standard error and 1, as before.

**Two things to know.** Typer's trace of an error that nobody caught can show local variables, and a command has keys among them: each app is made with `pretty_exceptions_show_locals=False`. And only `__main__.py` imports Typer: a piece that is used as a library still imports what it did, the log nothing but the standard library. `tests/test_pieces.py` holds both halves of that.

**Found on the way.** Typer 0.29 carries its own copy of Click, so its usage errors are not the installed Click's; `main` lets Typer end a command its own way and reads the code.

**Run.** 341 tests in all, about 26 seconds; pyright finds nothing. One test is new, for where Typer is imported. A command starts in 0.08 seconds as measured. No deliberate breaks of their own: the commands are the old ones under the old tests.

**Dependencies, new:** `typer` (MIT), and with it `rich` (MIT) and `shellingham` (ISC).

**Where it leads, in his words, not built:** "I'd like to have a `tb` CLI eventually too for operations that we can extend easily. This would talk to the REST endpoint though, so the REST surface starts shaping into a control plane. So `tb serve` and `tb auth login` which stores a token. The usual kubernetes style patterns." And: "The way I'd done it so far was to first build an SDK which wraps the HTTP surface and then implement the CLI in terms of the SDK". The commands of today work on the files of a deployment and ask for no token; `tb` would talk to a running one.

**Decided by Richard the same day, of the SDK:** "Anything speak against `tinderbox.sdk`? I guess you may want to install it without any dependency on the rest of the package." Claude: the name is fine, and installing it alone needs a distribution of its own, which the namespace `tinderbox` already allows; by the import rule it is a piece. Richard: "Agreed." Not built.

## The bridge, shaped (2026-12-03)

Richard: "Bridge next, though I presume? SDK can wait." And then: "Show the shape". Not built when this was written.

**As shaped.** The bridge follows the host's log and writes, for each message, the facts that the deployment says it makes. Only values that a message binds are written, never a constant: a value is bound once, so writing it twice or late gives the same facts. It writes through the gate, as a role of its own. Its position is a mark in the knowledge store, written in the same transaction as the facts: the bridge reads it back at each start, and the store keeps it without reading what is in it.

**Two questions were his, and he took Claude's lean for both** ("On the two proposals, I agree with both your leans"):

| Question | Decided |
|---|---|
| How a deployment says which facts a message makes | In the deployment file, by protocol and message; not in the protocol, so flint-lang is not touched. The step from an entry to changes is one method, which a deployment can write in code. |
| An entry that cannot be applied | It is set aside, with its offset and the error, beside the position; the stream goes on; it is tried again at each start and when the operator asks. |

**The consistency model has a record,** at his word ("I want a record of this. It's important to make the consistency model explicit and I might want to strengthen it later and not forget your suggestion."): [0001](contributing/decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md), the first decision record. An agent can be asked before the facts of the entry that caused its turn are written; the dispatcher does not wait; the record says what is complete, what is eventual, and the strengthening that was left out.

## The bridge, built (2026-12-03)

Richard, after the shape, the record and his question about the mark: "Build it". It is step 6 of the order of work, and the last piece of the first picture.

**What is there.** `tinderbox.bridge`, a third surface: `Facts`, which says for a protocol and a message the entities and links that the message makes, each value a parameter of the message; `Bridge`, which follows the log and writes those facts, with its place as a mark in the knowledge base, kept in the same step; an entry that the knowledge base refuses is set aside and tried again at each start and at `retry`; `rewind` applies the log again from an offset. As a plugin, `bridge` writes through the gate as a role of its own. In the knowledge piece: a mark, a JSON document under a name that is kept with a batch and that the store does not read; and `Merge`, a change that sets some properties of an entity and makes it when it is not there. In the service: `marks`, a noun of its own, which a `*` does not reach. The returns desk's deployment file has a bridge, and its knowledge base a `Return` for each return, linked to its order. [bridge.md](bridge.md) has the rules.

**What differs from the shape.** Three things, each found while building. A bridge that is asked to stop first comes to the end of the log: else a deployment that ends right after its last message leaves that message's facts for the next start. The knowledge base got a change of its own, `Merge`, for "made if it is not there, and set": the bridge would else read each entity before it wrote. And reading the log and applying what was read are one step under one lock, so that a rewind cannot come between them; a guard that the first version had for that case is gone.

**Run.** 357 tests in all, about 28 seconds; pyright finds nothing. 16 are new: FACT-1 and 2, BRIDGE-1 to 10, STORE-10, KB-10 and 11, VIEW-9. Of 51 deliberate breaks, 40 each failed a test at once. Three failed only at the time limit of the script; the waits are bounded now. Eight passed: seven got an assertion or a test that now fails for them, and one was the guard above, which the restructuring removed. Two of the seven were of the kind met before: a subclass for the tests stood in front of the plugin's own step, so the step itself was not run. By hand, the example deployment with a function at support: four returns to their end, 40 entries, the mark at 40, nothing set aside, a `Return` for each with what its messages bound.

**Lines.** Source: 564 new in `tinderbox.bridge`, and about 110 added in the knowledge piece and the service. Tests: 722 new, and about 110 added. Documents: `bridge.md` 179 new, the record 31, and about 60 added in the others.

**Not built:** a route or a command for what is set aside and for a rewind; the strengthening of record 0001; facts of messages that were received from another host.

## The consumers of the log, for an operator (2026-12-03)

Richard, asked what came next after the bridge: "Bridge routes". The bridge had `position()`, `retry()` and `rewind()`, and no route reached them.

**A finding that needed his word.** The routes are in `tinderbox.rest` and the bridge is `tinderbox.bridge`: two surfaces, and no surface imports another (`tests/test_pieces.py`). Claude put three ways to him: a port in the runtime that the bridge attaches to; routes in the bridge, which then imports the HTTP surface; or the HTTP surface importing the bridge. The second and third change the rule. He took the first. Claude's word for the port was "follower". Richard: "I'd rather call it 'subscriber' or 'consumer' since 'follower' isn't commonly used". It is `Consumer`: the word he had used before, and Kafka's for a reader that is assigned the log and seeks to an offset that it stored itself. Then: "Build it".

**What is there.** In the runtime service: the port `Consumer` (`position`, `retry`, `rewind`), `Runtime.attach(name, consumer)`, and for an operator `Operating.consumers()`, `retry(name)` and `rewind(name, offset)`. In the HTTP surface, with `runtime-routes`: `GET /consumers`, `POST /consumers/{name}/retry` and `POST /consumers/{name}/rewind`. The bridge's plugin attaches its bridge by the id of its entry; the bridge class is as it was, since it had the three methods already. [runtime.md](runtime.md), "The consumers of the log", has the rules CONSUMER-1 to 4.

**What differs from the shape.** A second consumer by a name is `TwoConsumers`, beside `TwoFillers`; the shape said `SameName`, which is of two protocols. The routes are a module of their own, `rest/consumers.py`, with their own tag. The body of a rewind must name its offset. And the route checks no offset: whether the log has it is the consumer's to say.

**Run.** 361 tests in all, about 30 seconds; pyright finds nothing. Four are new, CONSUMER-1 to 4; BRIDGE-9, TURN-5 and TURN-6 each got an assertion. Of 26 deliberate breaks, each failed a test at once. No run against a model: nothing here is on a model's side.

**Lines.** Source: 265 added, 9 removed; the port and its types are 107 of them, the routes 78. Tests: 307 added, 4 removed. Documents: about 70 added, 7 removed.

**Not built:** a command for a consumer of a deployment that does not run; the strengthening of record 0001, for which the port is where a step would go; `tinderbox.sdk` and `tb`.

## The log as a stream of events (2026-12-03)

Richard, of building an application on this stack as he had on the platform (`~/Projects/agents/knap`): "This depends heavily on being able to register a consumer which exposes an SSE stream and treating the plane as an event source. Would this fit our consumer model, so that we can register an SSE event source as a plugin and expose it via the REST API?"

**The answer that the build follows.** Yes as a plugin over the HTTP surface, and with no consumer registered: knap's `knap-ui` consumer existed so that a stream could start "from now", and here each read names its offset. A stream is not a `Consumer` of the port built the same day, which is the operator's view of something durable in the deployment; knap's board model would be one. Three choices were put to him with Claude's lean on each, and he said "Build it": an operator gets each entry and a role its own; the stream is of the log and waits for no consumer; nothing new for a browser's sign-in. He asked whether only `from=latest` was meant, which "would make it at most once": no, a reader names an offset, `earliest` or `latest`, and one that keeps its offset gets each entry at least once. And how one thread serves many streams: each reads from its own offset, and only the wait at the end of the log is shared.

**What is there.** In the runtime service: `Feed` (`start`, `after`, `follow`, `run`, `stop`, `wake`), `Runtime.watching(role)`, and `shows(entry)` on `Operating` and `Acting`. In the HTTP surface: `GET /events` as server-sent events, with FastAPI's own SSE support and no new dependency; the plugin `event-routes`; and `RestApp.closing`, by which the web server tells the app before it stops, so that an open stream is not waited for. [runtime.md](runtime.md), "The log as a stream", has the rules EVENT-1 to 7.

**What differs from the shape.** The feed is made on the runtime, not on the log, so that the app shares one thing. `Feed.wake` is public: a test needs the moment right after a read. The feed's task has no stop of its own and is cancelled when the deployment stops; its readers end with it. A role's `shows` asks for the role and a message of its protocol, and not for the form: the entry of a turn has no message.

**Found while building.** A reader that began before the feed's task did could wait for an entry that was there by then; the task now wakes the readers when it begins. On the wire FastAPI writes `data:` before `id:`.

**Run.** 368 tests in all, about 33 seconds; pyright finds nothing. Seven are new, EVENT-1 to 7; the three over HTTP run against the real web server on a port of the machine, since a stream that does not end cannot be read through a client that waits for the whole answer. Of 46 deliberate breaks, 39 failed a test at once. Seven passed: five got a test, and two showed code that did nothing, which was removed. A second run of the 44 that were left: each failed a test. By hand under the web server, with a function at each role: one return came to an operator's stream as twelve events and to support's as its four.

**Lines.** Source: about 333 added, 8 removed; the feed is 155 of them and the route 73. Tests: about 504 added. Documents: about 95 added.

**Not built:** an event held back until a consumer has passed its entry; a session for a browser; a filter by kind; a paged read of the log; `tinderbox.sdk` and `tb`.

## A session and CORS for a page, and Kindling begun (2026-12-03)

Richard, of a demonstration application in this repository, as knap was on the platform: "What's not clear is how much will be done with plugins and how much will be outside of it like a BFF as with `knap`. How would you delineate this?" Claude's answer drew the line at the token: a plugin is what the deployment trusts and runs without one; what is outside holds a token for a role. By that line most of knap's backend goes away. Richard: "Okay, so if the BFF goes away, then a CORS plugin and session handling starts making sense because the browser will be talking directly to the REST surface." Of the build: "I'd like to hand that off to an Opus 5.5 sub-agent", which is to "report any friction and be able to either stop and make feature requests if it finds something awkward, or record it for a second iteration." And: "Let's build the software factory, and I think 'kindling' is a nicer name for it."

**What is there in Tinderbox.** In the HTTP surface: `browser.py` (`Sessions`, `Origins`, `CrossSite`), the two routes of `session.py`, the plugins `session` and `cors`, `RestApp.wrap` for a middleware, and one dependency that reads the token of a request from its header or, in a deployment with sessions, from the cookie (`deps.Bearer`). CORS is Starlette's own middleware. [server.md](server.md), "For a page in a browser", has the rules SESSION-1 to 4 and CORS-1 to 2.

**What differs from the sketch.** The sketch had the cookie taken on reads only. That does not outlast a page that is loaded again, which has the cookie and no token in its hands, so the cookie is taken on every route and a write by cookie is asked where its page is from. That check is by `Sec-Fetch-Site`, which a browser sets itself, and by `Origin` against `Host` for one that does not; a request with neither is not a browser's.

**It touches tripwire 2,** "put a refusal in a surface": `CrossSite` is refused in `tinderbox.rest`. Claude's argument for leaving it there: it is about a header of HTTP that no service sees, as the 401 for a request with no token is. The principles are Richard's to accept, and so is this.

**Run.** 375 tests in all, about 36 seconds; pyright finds nothing. Seven are new; one is over the real web server, for the stream by cookie. Of 58 deliberate breaks, 57 failed a test at once; the one that passed got an assertion, and then failed. By hand in a real browser (the app's own pane), with a page at `http://localhost:5188` and the app at `http://localhost:8765`: sign-in 200 with no token in the answer, the cookie not readable by the page, `GET /me` by cookie, a write by cookie 201, the entry arriving through an `EventSource` with the cookie, sign-out, then 401. The same page from `http://127.0.0.1:5188`, which the deployment did not name, could not call the app at all.

**Lines.** Source: 338 added, 13 removed; `browser.py` is 134 of them and `session.py` 46. Tests: 333 added, 1 removed. Documents of Tinderbox: 84 added, 5 removed, this section among them.

**Kindling** is `apps/kindling/`: a project of its own that depends on Tinderbox, which does not import it. It has no code yet: a README with what Richard said and the line between a plugin and the outside, the brief for whoever builds it, the form of a friction note, and the first iteration as Claude proposes it. Nobody has been set to build it.

**Not built:** a way to change the role of a session; the cookie in the OpenAPI document; a plugin that serves a page's files; a plugin for an MCP server's tools.

## Kindling's first iteration, and three of its findings answered (2026-12-03)

Richard: "Start it", for an Opus sub-agent on `apps/kindling/docs/iteration-1.md`, and after its report "Fix them", for the three findings that need no decision of his.

**What the sub-agent built,** under `apps/kindling/` only: the protocol `Work` (assign, up to three passes of patch and review, one outcome), a function at the worker, the deployment file with Tinderbox's plugins alone, and a page on Lit and Web Awesome that talks to the HTTP surface with a session cookie. Kindling needed no plugin of its own. It stopped at no blocker and wrote six notes ([apps/kindling/docs/friction/](../apps/kindling/docs/friction/README.md)).

**Checked by Claude.** Its 6 tests and pyright pass when run again; no file outside `apps/kindling/` was changed; the page has the four packages that the brief names. The story was walked by hand in the app's browser pane, one person after another: the lead added a project and a task and assigned it, the first patch came with no reload, the reviewer sent it back and took the second, and the operator's page showed no parked turn and the bridge level with the log. Not seen: two people at once, and a task that depends on another, in a browser.

**The six notes, as Claude reads them.**

| Note | What it is | State |
|---|---|---|
| 001: no way from a charter to a document | A missing command | Built: `python -m tinderbox.runtime compile` (first named `document`; Richard: "Please call it `compile`"), RUNTIME-11 |
| 002: the form of a filled template is not written | A gap in the documents | An example in [runtime.md](runtime.md), "Over HTTP" |
| 006: a quoted value in a list finds nothing | A defect of the parser that came from the platform | Built: FIND-9 in [knowledge.md](knowledge.md) |
| 004: the engine takes the assignment of a blocked task | By design (principle 6). The rule is the application's | Nothing in Tinderbox |
| 005: a person signs in with a made key | A small missing feature: the shell commands take no key | Open, Richard's |
| 003: a person's page follows only its role's messages | A real choice: what tells a page that the knowledge base changed | Open, Richard's |

**What is there for the three.** `document_of(charter, name=None, budget=3000)` in the runtime service, with `NoSuchProtocol` and `NotShownSafe`, and the command over it; it makes the example's `refund.protocol.json` to the byte. `parse_quoted` in the knowledge piece's query parser, used by the list of an `in` and by a group. `testpaths` in the root's `pyproject.toml`, so that Tinderbox's suite does not run what is under `apps/`.

**One thing for flint-lang, not changed from here:** `flint.verifier.verdict.verdict` gives a plain `dict` where `ProtocolDocument.with_verdict` asks for a `Verdict`, so whoever puts the two together casts.

**Run.** 377 tests of Tinderbox, about 36 seconds, and Kindling's 6; pyright finds nothing. Two are new, FIND-9 and RUNTIME-11. Of 24 deliberate breaks each failed a test; two pieces of code that no test could reach were removed before the run (a second ask of the loader, and a condition that was always true).

**Lines for the three.** Source: 128 added, 13 removed. Tests: 80 added, 1 removed. Documents: 29 added, 1 removed, without this section.

## To operate takes scopes, and the pieces' own nouns have their owner before a dot (2026-12-04)

Richard, of the people at a page: "I thought an operator would be viewing the UI and the agents are just workers within it." A role can be a role of a protocol and operate as well, which he had concluded too: "we'd need both, so good to see tinderbox can already do it." Then: "the `Operator` is a separate class in tinderbox. Can it also be constrained with scopes against the API?" It could not: a role named under `operators:` on the runtime did everything. He asked for the shape, and of the nouns that it would add to the gate's flat list: "let's use prefixes to keep the namespaces clean." He had missed that the gate has a store of its own: "Our architecture has surprised me twice with being in the right shape already."

**What is there.**

- **In the gate:** a noun with a dot is somebody's own (`runtime.parked`, `gate.grants`), and a `*` for the noun does not reach it (`Scope.allows`). `Refused` and `Scopes.need` are here now, one refusal for whoever asks. An owner tells the gate which nouns it has (`own`); `held(role)` is what a role holds, none for a role that the gate has not. A gate has a directory and commands of its own, `python -m tinderbox.gate`, for a deployment with no knowledge service. [gate.md](gate.md): SCOPE-4, GATE-8 to 10.
- **In the knowledge service:** its four nouns are `knowledge.ontology`, `knowledge.marks`, `gate.grants` and `identity.principals`. The list of reserved words is gone, and an entity type can have any name.
- **In the runtime:** `Operating(runtime, scopes)` refuses by scopes on `runtime.log`, `runtime.parked` and `runtime.consumers`; `runtime.operating(scopes)` and `runtime.watching(role, scopes)`. The `operators` list, its setting and `NotAnOperator` are gone. The runtime reads the gate's `Scopes` type and nothing else of it.
- **In the HTTP surface:** the app has the gate as it has the identity (`RestApp(identity, gate)`, `Held`), the `rest` plugin needs one and tells it the runtime's nouns, the knowledge server provides its own, and the plugin `gate` provides one from a directory.

**Choices that Claude made, to overrule.**

| Choice | Why |
|---|---|
| The app needs a gate, always. | One dependency says what a caller holds, for the runtime's routes and for any plugin's. The cost: a deployment with no knowledge server names the plugin `gate` and makes its directory. |
| A noun of an owner that the gate was not told of is not checked. | The service's shell commands do not know the runtime. A running deployment tells its gate, so a grant over HTTP is checked and `stale()` finds a wrong one. |
| No `*` within an owner (`runtime.*:read`). | Nobody asked, and each noun named is what the refusal says. |
| The four nouns were renamed with no way back. | No compatibility branch: every grant on them is made again. |

**It reverses a choice of 2026-12-03,** "operators are named on the `runtime` entry", which was made so that the runtime would not ask the knowledge server's gate. The two services still do not know each other: the surface asks the gate, and the runtime is handed the scopes.

**It touches principle 7,** which keeps three questions apart: what a role may read in the knowledge base, who may submit as a role, and what a role knows. Operating is a fourth, answered now by the gate; and `runtime.log:read` gives a role more than its protocol does, which the `operators` list did too, less visibly.

**Run.** 382 tests of Tinderbox in about 35 seconds, and Kindling's 6; pyright finds nothing. New: SCOPE-4, GATE-8 to 10, and the operator's rules rewritten for scopes (ACT-4, TURN-4, CONSUMER-2 to 4, EVENT-3). Of 36 deliberate breaks, 35 failed a test at once; the one that passed showed a sort that the store had done already, which was removed.

**Lines, about.** Source: 450 added, 165 removed; the gate's commands are 101 of them. Tests: 300 added, 105 removed. The count is not exact: some of the files hold the session and CORS work too, which is not committed either. Claude's guess beforehand was 300 of source.

**Not built:** a `*` within an owner; the cookie and the scopes in the OpenAPI document; who may submit as a role is still the host's own question.

## Kindling's second iteration, and seven of its findings answered (2026-12-04)

Richard: "Start Kindling iteration 2". The scope was Claude's reading of what he had said (`apps/kindling/docs/iteration-2.md`): the people at the page keep their roles of the protocol and hold `runtime.log:read`; the worker is an agent with the knowledge tools, laid over the function by a patch that is given by name; a project's makeup, its components and its documents by their sections, is in the knowledge base, and Tinderbox is the first project. The sub-agent built it with no blocker and left nine notes, 007 to 015. It asked no model. Claude then ran the agent's deployment by hand against a model, in a browser: two passes of one task, 18 requests, and each message on the open page with no reload.

On Richard's "Fix the seven", the notes that needed no decision:

| Note | What was wrong | What Tinderbox got |
|---|---|---|
| 008 | `docs/contributing/architecture/primitives.yaml` was not read by a YAML parser: a `summary` was a plain text over several lines, and two of them had a line that ends in a colon. Claude's fault. | Each `summary` is a folded text, `>-`, and `tests/test_primitives.py` loads the file and holds its groups and its paths. |
| 013 | `docs/runtime.md`, "Known limits", still said that a session is not built. Claude's fault. | The two limits say what is so. The limit beside them, "no scope on the runtime's routes", is now "on a role's own turns". |
| 007 | A patch that names another plugin for an id keeps the settings that are there, and no document said so. | `docs/kernel.md`, "Patches", with what a deployment does instead; CONFIG-2 says it and its test holds it; a known limit. The behaviour is as it was. |
| 010 | Only a model's key comes from the environment. | `docs/runtime.md`, "The model of an entry": a machine's endpoint goes in a patch that is given by name. No `url_env`. |
| 011 | With one message that a role can send, the decision is not in the form that the document gave. | A sentence in `docs/fillers.md`. |
| 014 | The arguments of the knowledge tools were in the source alone. | `docs/tools.md`: the arguments, the direction of `incoming`, and what comes back. |
| 015 | The form of a change in `POST /batch` was in no document. | `docs/server.md`: an example, and the members of each change. |

**Two notes are Richard's to decide.** 009: an entity whose id has a slash cannot be read by `GET /entities/{type}/{id}`; either the route takes the id as a path, or the document says that such an id is read by a list. 012, with 003: a page that shows one enactment reads the whole log from its start, because the stream has no filter and `GET /record` is the role's own record.

**Run.** `tests/kernel`, `tests/test_primitives.py` and `tests/test_pieces.py`: 25 tests; pyright finds nothing in what changed. The example of a batch in `docs/server.md` was read by the models of a change. Lines: no line of source changed. Tests: 8 lines added to CONFIG-2's test, and one new file of 47 lines. The rest is documents.

## The id of one entity is the rest of the path (2026-12-04)

Kindling's note 009: an entity whose id has a slash was not read by `GET /entities/{type}/{id}`, though the page escaped it. Richard asked: "we have no restriction on entity ids do we? If not, shouldn't the ID be URL escaped?", and then whether ids should be generated, "so we separate names from identifiers".

- **Whose limit it is.** The web server decodes a path before a route is looked for, so `%2F` is a `/` again, and `{id}` is one part of a path. That is HTTP as nearly every server has it, not FastAPI alone.
- **Generated ids were not taken.** They would make a path safe, and the id that is given would come back as a unique name: the bridge finds an entity by a protocol's key, a merge that is applied twice must find the same entity, and an import that is run again must change nothing. Each writer from outside would look the id up first.
- **Ids are not restricted either.** A protocol's key is any text and the bridge uses it as the id; a rule on ids would set aside the facts of a message that the protocol allowed.
- **Richard: "Agreed, take the id as a path on the entity routes."** The four routes are `/entities/{type}/{id:path}`. REST-13 and its test hold it.

| Choice of Claude's | Why, and what it costs |
|---|---|
| No case for the empty id. | A path takes any id, and one more special case would be a second rule. The cost: `/entities/Order/` is the entity with the empty id and no more a redirect to the list, and `PUT` there makes that entity. |
| The limits are written, not closed. | `.` and `..` are taken out of a path by the client; a proxy may make `//` one slash or refuse `%2F`. Such an entity is read by a list and written by a batch (`docs/server.md`, "Known limits"). |
| A principal's name is as it was. | It has no rule on its characters and stands in three paths, two with something after it. Nobody has made one with a slash. Not looked into. |

**Run.** The surface's, the service's and the bridge's tests: 64, and Kindling's 12. Each of the four routes put back to `{id}` in turn failed REST-13's test. Lines: 5 of source changed, the four routes and a docstring; 21 of tests added.

## Trajectories: what an agent did in a turn, kept beside the log (2026-12-04)

Kindling's notes 012 and 003 were about what a page reads of one task. Claude had taken a task's history to be its messages. Richard: "First, what defines a task's history? The `knap` project used the AG-UI features baked into `flint-platform` to get detailed trajectories (tool call, intermediate outputs, etc.)." So a history has two parts, the record and the trajectory, and Tinderbox kept nothing of the second.

- **Where it lives.** Richard: "Beside it, as a plugin keyed by the turn." [Record 0002](contributing/decisions/0002-a-trajectory-is-not-in-the-log.md) has it, with the tripwire that Claude had missed before he decided: it is a store that the log cannot make again. Richard, on reading that: "I agree. This is really closer to telemetry or logging than event sourcing."
- **Built on** "Build it, with the retention setting, although if this will serve as episodic memory by default it might be desirable to have it retained indefinitely (or to max int, whatever)". So everything is kept unless a deployment says for how long.

**What is there** ([trajectory.md](trajectory.md)). A piece, `tinderbox.trajectory`: the name of a turn, a run for each ask, and a SQLite store of AG-UI's events. The agent filler tells an observer each thing that the model is sent and answers (AGENT-15). The runtime has `observe`, and tells each observer what came of an ask. The `Recorder` keeps it and ends each run with the cause, the attempt and the offset of the message, so a run is joined to the log exactly. Two plugins, `trajectory` and `trajectory-routes`; one scope, `trajectory.events:read`. Rules TRAJ-1 to TRAJ-13.

| Choice of Claude's | Why, and what it costs |
|---|---|
| The run of Pydantic AI is gone through step by step; its event stream is not used. | A listener on that stream makes Pydantic AI ask every model for a streamed answer, which a probe showed: the function model of the tests refused it. The cost: nothing letter by letter, and Pydantic AI's AG-UI adapter is not used. |
| `Runtime.observe` in place of the `Observers` port that the shape had. | An observer is told of every role, so it is the runtime's, beside `tell` and `attach`. |
| AG-UI's events, and one more dependency, `ag-ui-protocol` (MIT). | The form that `knap`'s page read. |
| What a tool gave is kept whole unless `longest` is set. | "Episodic memory by default." In the run by hand one search gave 34,000 characters. |

**What it is not yet:** nothing in Kindling uses it; a decision model and a function tell nothing; an agent does not read its own trajectories.

**Run.** 400 tests of Tinderbox in about 39 seconds; pyright finds nothing. Fifty deliberate breaks: 47 failed a test at once, two showed an assertion that was missing and fail one now, and one changes nothing that can be seen. By hand against a model, with Kindling's agent: one pass, 135 seconds, 116 events, the run ended with the offset of the worker's `Patch1`.

**Lines.** Source: about 1,100 added, 8 removed; 900 of them in seven new files. Tests: about 650 added. Claude's guess beforehand was 450 of source and 350 of tests: both were low by about half.

## A plugin may change anything, at its author's own risk (2026-12-04)

Richard had another model read Cordis for how plugins signal each other and change what is there: events that every listener hears, events where the first answer wins, events that are middleware with a `next()`, a service that a second provider replaces, and scopes. He asked whether Tinderbox's kernel has such things. It has not: it has services by their type, and each service writes its own place to register (`Runtime.tell`, `attach`, `observe`, `Toolsets.offer`, `RestApp.include`, `Gate.own`); two providers of one type are a `Clash`, and nothing is replaced while it runs.

Claude said that middleware around the sending of a message is what the principles forbid, a refusal between a message that is enabled and its entry, and that the question was where it is allowed. Richard: "Allowed everywhere. As Larry Wall said 'Perl doesn't have an infatuation with enforced privacy. It would prefer that you stayed out of its living room because you weren't invited, not because it has a shotgun.' What I mean is, if you're going to be overriding core parts that change protocol dispatch behaviour, you're on your own and assumed to have a good reason for it."

So the rule is about what Tinderbox itself does, and not about what a plugin may do. Tinderbox's own pieces add no refusal on the way of a message; a plugin of a deployment may put itself anywhere, and answers for it. Tripwires 2 and 3 in `PRINCIPLES.md` were written as if nothing may. Richard, the same day: "I think we can separate kernel features, from Tinderbox's own implementation. Tinderbox itself doesn't need to use interceptions, but someone building an app like Kindling might want to have the flexibility." On his "Yes, put it in": principle 13, "the kernel offers; Tinderbox's own pieces abstain"; tripwires 2 and 3 are about Tinderbox's own code; and tripwire 9 asks whether a part of Tinderbox's own needs an interception to work. To listen is not to intercept: the bridge and the recorder hear, and change nothing on a message's way. One case of Tinderbox's own still trips tripwire 2 as it is written: the `session` plugin refuses a write by cookie from a page that is not trusted. Nothing is built: the kernel has no events yet, and the four hand-written places to register are the first thing that one event of the kernel would replace.

## Events in the kernel, and the hand-written hooks moved onto them (2026-12-04)

Richard: "Then make a pass over the plugin machinery. Don't take Sonnet's words as final. Check the Cordis sources yourself to understand how these features work. Then consolidate the signaling as you suggested accordingly, perhaps looking for opportunity to use that for the Pydantic AI trajectory recording (which is what lead me to investigate this in the first place)."

**What Cordis's source says** (version 4.0.5, as DeepSeek's harness has it; MIT; nothing copied). The other model's account of the events was right: a listener by `ctx.on`, removed when its plugin unloads, and five ways of firing that whoever fires chooses, `emit`, `parallel`, `serial`, `bail` and `waterfall`. Its account of services was not: it said that a second provider takes the place of the first. `reflect.ts` raises an error for a second provider in one scope ("has been registered at"). A service changes hands by a scope of its own (`ctx.isolate`), or because services come and go while Cordis runs and whoever injects one is started again; and reading a service is itself a waterfall (`internal/get`), which is the way to put oneself around one.

**What Claude had said that was not so:** that `tell`, `attach`, `offer` and `observe` were four versions of one thing. Two are signals, `tell` and `observe`. `attach` and `offer` are lists that a plugin adds to, as `include` and `fill` are, and Cordis keeps such lists in its services too. They stay.

**What is there** ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Events"; KERNEL-10 to 15). `tinderbox.kernel.Events`, with the five ways; a plugin listens with `ctx.on(Class, listener)` until it is unmounted, and fires with `ctx.events`. An event is an object of a class of its owner's.

| Was | Is |
|---|---|
| `Runtime.tell` | `TurnParked` |
| `Runtime.observe` and the `Observer` | `AgentEvent`, `AskEnded`; the recorder of trajectories listens to them |
| `RestApp.closing`, `RestApp.close` | `AppClosing` |
| Nothing | `Asking`: a waterfall around each ask of a filler. Tinderbox has no listener for it (principle 13, tripwire 9). RUNTIME-12. |

| Choice of Claude's | Why, and what it costs |
|---|---|
| An event is named by its class, not by a text. | As a service is. A listener is typed, and an owner's events are found in its module. |
| `emit` and `bail` refuse a coroutine function. | Cordis lets the promise go; in Python what a coroutine function returned would never run. |
| `next` takes another event. | Cordis's listeners change the arguments in place; an event here is not changed in place. |
| One waterfall, `Asking`, and none around a tool call or a request to a model. | It is the dispatch, which Richard named. Pydantic AI has hooks around a tool call and a request, which could be fired as events; nobody needs them yet. |
| No scopes, no service that comes or goes, no event about the kernel itself. | The kernel mounts at start and unmounts at stop (a choice of 2026-12-02), and has no tree of plugins. |
| What a listener of `TurnParked` raises ends the run, as one group. | As a function of `tell` did; an operator who cannot be told should be noticed. |

**Run.** 408 tests of Tinderbox, and Kindling's 12; pyright finds nothing. Thirty-one deliberate breaks: 28 failed a test at once, and three showed an assertion that was missing and fail one now.

## Around a request to the model and around a tool (2026-12-04)

Claude had left these two out of the first pass: "Nothing wraps a tool call or a model request yet." Richard: "Commit and then add this please."

**What is there.** `ModelRequesting` and `ToolCalling`, two more waterfalls of the runtime (RUNTIME-13, ROLE-11). Pydantic AI has a hook around each, on what it calls a capability; `FiresEvents` is one that fires the kernel's events from them, and the plugin `agent` gives it to its filler. The agent filler takes `capabilities=` for it, so a deployment can give Pydantic AI's own as well. A listener sees the turn, and Pydantic AI's request or the tool's name and arguments; it goes on, hands something else on, or answers in the tool's or the model's place. Tinderbox has no listener of its own.

**For the trajectories nothing changed.** Richard had asked to look for a use there. The filler tells what the model is sent before each request and what it answered after, and a tool's result before the next request: a hook around the tool would tell it no sooner by any time that a page sees, and to hear by being around something is what principle 13 keeps Tinderbox's own plugins from. The recorder listens; it is around nothing.

**A run by hand,** with Kindling's agent and a plugin of the run's own around both: nine tools and eleven requests in 177 seconds. The plugin saw what the trajectory cannot say as plainly: a request took 1.4 seconds with one message and 56 with twenty-one, because four searches had each given about 30,000 characters. To cut what a tool gives before the model sees it is the first thing such a listener is good for.

**Run.** 410 tests of Tinderbox; pyright finds nothing; seven deliberate breaks, each of which failed a test at once.

## The class of an event says how it is fired (2026-12-04)

Claude had named two things that the events lacked: nothing showed who is around what, and a listener of the wrong shape failed when its event was fired. Richard, on the first: "The developer remains accountable. Know what the plugin does, or don't install it. However, something informative during startup in the stdout logs might be good", and later, "Python doesn't stop you from monkey patching anything anyway, so those guarantees are weak regardless." So each listener is one line of the program's log when its plugin is mounted, and no more. On the second he asked for the shape, and then: "Typed event classes".

**What is there** ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), KERNEL-16). An event is `Told`, `Asked[R]` (first written as `Question[R]`) or `Around[R]`. That says which of the five ways it is fired with and what a listener takes: the event, or the event and `next`. Pyright refuses a listener of another shape and an event fired another way; `on` refuses the first when a plugin is mounted, and each way of firing the second. The log says `listens to`, `answers` or `is around`.

| Choice of Claude's | Why, and what it costs |
|---|---|
| An owner does not fire one event in two ways. | Cordis lets whoever fires choose each time. No event here needed that, and the shape of a listener could not be known otherwise. |
| `Question`, not `Asked`. | The host has an `Asked` already: what came of an ask of a filler. **Changed the same day** at Richard's word: "rename `Question` to `Asked` to get naming in line with `Told` (a question is a noun, not an event)". The kernel's is `tinderbox.kernel.Asked` and the host's `tinderbox.host.Asked`; no module names both yet, and one that does names one of them otherwise. |
| What a listener returns is not held to `R`. | Python's types cannot say "a listener of this class of event returns its `R`" without a second mechanism. The result of firing is typed by the class. |
| A function whose arguments Python cannot read is taken. | Some that are built in are so. |

**Run.** 411 tests; pyright finds nothing. Twelve deliberate breaks: eleven failed a test at once, and one showed an assertion that used a function whose arguments can be read after all.

## Who Tinderbox is for, and groups in the kernel (2026-12-04)

Claude had left Cordis's tree out of the events, and had said that `isolate` was not needed: "whoever wants two runs two". Richard asked why there is no tree, "Aren't we limiting ourselves there?", and then said who Tinderbox is for:

- "Regarding multi-tenancy: I wanted to skip that specifically to avoid complexity for the 'lite' version, but that shouldn't preclude someone from being able to build it through the plugin architecture if they wanted. I would very much like to provide mechanisms."
- "Imagine a software company who takes client projects, perhaps in a given industry (e-commerce, finance, or insurance, say). This boutique company wants to write bespoke systems which can apply agentic AI to help automate parts of their business processes, at the lowest possible engineering cost while keeping the customer happy with tailor made solutions. This would require something exactly like Cordis: a lego box of components and a well designed plugin system to assemble the building blocks."
- "Kindling is there to demonstrate what this feels like, but should not be the only use case we consider."

So the question for a part of the kernel is whether a deployment could build a thing without changing Tinderbox, and not whether Tinderbox itself has a use for it. "No tenants" and "lite" say what Tinderbox ships, as principle 13 says of refusals. Principles 9 and 10 were reworded to say so on Richard's word of the same day ("Reword principles 9 and 10 as you suggested"): "no tenants of Tinderbox's own", and "lite pieces, a general kernel".

**What is there** ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Groups"; KERNEL-17 to 21, ROLE-12). A plugin mounts a group of plugins under itself, `ctx.group(plugins)`. A need is met in the group or else above; two groups side by side each have their own; the kernel is the group at the top. The plugin `group` mounts a list of entries, its own or a file's. On the shape, Richard: "Build it, allow shadowing and log it, and events travelling both up and down as you suggest".

*Correction, 2026-12-05:* with [isolation for each service](firebox-isolation.md) a group no longer hides what its plugins provide. A service is shared by the whole kernel unless an entry says `isolate`, and `isolate: true` on a group gives what this paragraph describes. Events are unchanged.

| Choice of Claude's | Why, and what it costs |
|---|---|
| "Group", not "scope". | A scope is the gate's: `Task:read`. Cordis's word for some entries together is a group. |
| What a group provides is its own, always; nothing is named to be so. | Cordis shares a service with the whole tree unless a subtree isolates it by name. Here two tenants cannot see each other by forgetting a word. The cost: a service that every group is to share is provided above them. |
| `Plugin.needed(root)`, for a plugin whose needs follow from its settings. | The kernel finds the order before anything is mounted, and a group of entries needs what its entries need. |
| A group that starts with the kernel is told and begins with everybody. | So that a plugin of a group has what the others registered, as at the top. One that is mounted later starts by itself. |
| The events of a group are joined to the ones above when it is mounted. | `plan` makes groups to show them, and mounts nothing. |

**Not built.** The HTTP surface does not mount the app of a group under a path of its own, so two groups cannot both have routes yet. Richard's lean for it: "I'm leaning to the mounting side deciding so that a plugin doesn't need to know where it is mounted or reserve a namespace." Nothing writes a deployment file back, and nothing mounts a group from a route.

**Run.** 417 tests; pyright finds nothing. Thirty deliberate breaks, each of which failed a test at once.

## An app under a path of another (2026-12-04)

With groups, two tenants could each run their protocols and could not both be served: one app has one `/turns`. Claude named two ways, a prefix on the route plugins or an app for each group under a path. Richard: "The effect is the same: prefix or path mount still ends up describing prefixed routes. I'm leaning to the mounting side deciding so that a plugin doesn't need to know where it is mounted or reserve a namespace." Then: "Build path mounting".

**What is there** ([server.md](server.md), MOUNT-1 to 5). `RestApp.mount(path, app)`, and the plugin `mount`: `group` with a `path`. A group names a `rest` of its own, with its identity and its gate, and the entry that mounts it says where it is served. The cookie of a session is of the path of its app.

| Choice of Claude's | Why, and what it costs |
|---|---|
| The whole app of a group is mounted, with its own sign-in. | A tenant's people are its own, and a token of one is nothing to another. The cost: the app at the top needs an identity and a gate too. |
| The cookie's path is the app's. | Otherwise two desks on one host would overwrite each other's session. |
| `Group.own(service)`. | What is mounted is the group's own app: a group with none must not have the app above mounted under itself. |
| An app can be mounted after the one above was built. | For a plugin that adds a tenant while the deployment runs. |

**What Claude had said that was not so.** That a stream in a group ends because its plugin hears the web server at the top say that the app closes. It can hear it; but the tasks of a group end before those of the group above, so the group's feed has stopped before the server is asked to. A deliberate break showed it: with nothing heard below, the stream still ended.

**Run.** 422 tests; pyright finds nothing. Seventeen deliberate breaks: fifteen failed a test at once, one showed a case that a test lacked, and one changes nothing that this deployment can see, as said above.

## The kernel is firebox, a project of its own (2026-12-04)

Richard: "I'm actually thinking of hoisting the kernel into its own top-level package. It's so useful and general. Just need a name for it..." Of the names that Claude offered, with whether each was free on PyPI that day, he chose `firebox`: the chamber where the fuel burns, beside the tinderbox that is carried. Then, to where it should live: "Hoist it here".

**What moved.** `src/tinderbox/kernel/` is `firebox/src/firebox/`, `tests/kernel/` is `firebox/tests/`, and `docs/kernel.md` is `firebox/docs/kernel.md`. `firebox/` has a project file of its own, and Tinderbox depends on it. It is imported as `firebox`, run as `python -m firebox`, and the group of entry points is `firebox.plugins`. Nothing of `tinderbox.kernel` is left, and nothing stands in its place. **The sections above this one say `tinderbox.kernel`, as it was when they were written.**

| Choice of Claude's | Why, and what it costs |
|---|---|
| A project in this repository, with its own project file, tests and document. | Richard's "here". The kernel still changes week by week with Tinderbox; one directory moves out later. |
| One group of entry points, `firebox.plugins`, for every application. | A plugin's author names one group. The cost: two applications in one environment see each other's short names. |
| The file names of a deployment are as they were. | The loader takes the patch's name from the root file's, so `tinderbox.yml` is still Tinderbox's. Firebox's own examples say `firebox.yml`. |
| The rules keep their numbers, and the document moved as it is. | KERNEL-1 to 21 and CONFIG-1 to 7 are cited in many places. The cost: firebox's document still speaks of Tinderbox's plugins in places, and says so at its head. |
| Firebox is not a piece any more, and no piece imports it. | It is outside Tinderbox. `tests/test_pieces.py` holds that only a service or a surface names it; firebox's own test holds that it imports nothing built on it. |

**What is not done.** Firebox is not published, and `firebox` is a free name on PyPI: until it is published or the name is held, an install that fetches dependencies could fetch somebody else's `firebox`. Tinderbox and Kindling are installed with `--no-deps`, as before. The document is not yet split into what is firebox's and what is Tinderbox's.

## Firebox made ready to be public (2026-12-04)

Richard: "Tidy up the documentation. Let's get firebox ready to go up on github with a workflow." Then: "I'd like to publish it on PyPI", and "Apache license".

**The document is split.** `firebox/docs/kernel.md` is written for anyone who builds on firebox, and names no part of Tinderbox; the rules KERNEL-1 to 21 and CONFIG-1 to 7 are word for word as they were. What was about Tinderbox is [plugins.md](plugins.md): its plugins by name, the plugins of the knowledge server with PLUGIN-1 to 4, its events, and its own choices and limits.

**What firebox has now.** A README, the Apache licence, a changelog, an example that runs (`examples/greeter`), a workflow that runs the tests, the type check and the example on Python 3.13 and 3.14, and a workflow that builds and publishes to PyPI when a release is published, by trusted publishing and with no token. Version 0.1.0. One of its tests resolved three of Tinderbox's short names and now resolves its own `group`: with that, firebox's tests pass in an environment that has no Tinderbox.

| Choice of Claude's | Why, and what it costs |
|---|---|
| The type check is the usual one, not the strict one. | It is the level that all three projects are held to. Strict finds 30 things in the tests, none in what they hold. |
| The README's links are whole addresses. | PyPI shows the README and follows no relative link. The cost: they point at a repository that is not there until it is made. |
| A release is refused when its tag is not `v` and the version of the project file. | A wrong tag cannot publish under another number. |

**What is not done.** The repository is not made and nothing is pushed or published: each needs Richard's word.

## Firebox is published, and Tinderbox depends on the package (2026-12-04)

On Richard's "Yes, create it": the public repository `richardhundt/firebox`, from one fresh commit, so that none of this repository's history went up. On his word that the publisher was set up on PyPI: the release `v0.1.0`, which the release workflow published to PyPI by trusted publishing, with no token. Then, on "Yes, move it": Tinderbox names `firebox>=0.1` and the directory `firebox/` is gone from this repository.

| What | Where it is now |
|---|---|
| The kernel's source, tests, example and document | `github.com/richardhundt/firebox`; the checkout is beside this one, `../firebox` |
| The package | PyPI, `firebox`; `pip install -e '.[test]'` fetches it |
| What is Tinderbox's of the old document | [plugins.md](plugins.md) |
| The kernel's entry in the map of primitives | Tinderbox's five plugin modules and `docs/plugins.md` |

**To work on both at once,** install the checkout over the package: `_venv/bin/pip install -e ../firebox --no-deps`. **The sections above say `firebox/` as a directory here,** as it was when they were written; their links lead to the public document.

**What it costs.** A change that needs both is two commits in two repositories, and a release of firebox before Tinderbox can name it. Firebox's tests no longer run with Tinderbox's: they run in its own workflow.

## Firebox 0.2.0 and 0.3.0 (2026-12-05)

Richard, 2026-12-04, after he read how Cordis describes itself: "It seems problematic that a plugin cannot wait for a service. I'm sure the Cordis authors had a good reason for designing their kernel that way." Firebox 0.2.0 (2026-12-04) and 0.3.0 (2026-12-05) are the answer. The scope, with notes on the Cordis paper, is [firebox-reactive-lifecycle.md](firebox-reactive-lifecycle.md), and firebox's changelog lists each change.

| Version | What firebox gained |
|---|---|
| 0.2.0 | A plugin can be added, removed and replaced while the kernel runs. A plugin waits for a service that has no provider yet, and the kernel mounts the plugins that depend on a changed plugin again. |
| 0.3.0 | A service made for each consumer; kernel events for a plugin's state and its failure; the `supervisor` plugin; `apply` for a changed set of plugins; a reload of the deployment file on `SIGHUP`. |

Richard on the direction, 2026-12-05, of Koishi, the framework that Cordis comes from: it "is a system that learned the hard way what shape their kernel should have. It's not just theoretical, so it's genuinely worth taking their design decisions seriously, and not just depart on a whim." Firebox therefore starts from Cordis's design, and its reference lists each departure with its reason.

**What changed for Tinderbox.** Tinderbox requires `firebox>=0.3`. No source file of Tinderbox changed; two tests that compared the whole output of `plan` now compare the plugin lines only. `python -m firebox run` reloads the deployment file on `SIGHUP`, where the signal ended the process before.

**What Tinderbox does not use yet.** No part of Tinderbox changes the plugins of a running kernel, and no deployment file has a `supervisor` entry. A hand run of the knowledge-server example showed that a replaced route plugin did not reach the served app. The web server now serves the app as it is at each request ([plugins.md](plugins.md), PLUGIN-5 and "Known limits").

## A service takes a registration at any time (2026-12-05)

Kindling's fourth iteration put a broken function at the worker, under a supervisor. The part that failed was the runtime, and seven parts went down with it. Claude first changed firebox to suit Tinderbox's plugins, and Richard stopped that: "can we please not depart from Cordis unless we have a better reason than 'it was different before'. I know it was static when we started. […] The life-cycle really matters." The analysis that he asked for is [firebox-cordis-gaps.md](firebox-cordis-gaps.md).

The fault was in Tinderbox's services. The Cordis paper puts an obligation on the provider of a service (section 3.4.2): a registration takes effect when it is made and is withdrawn when its component unloads, in any order. Three of Tinderbox's services read their registrations once, when every plugin was mounted. Richard's rule for what follows: "it is no decision if the behaviour subsumes the paper"; a departure is an option, an addition, or at the boundary to the host.

| Service | Before | Now |
|---|---|---|
| The app's routes | Built once, when the web server's task started | The web server serves the app as it is at each request ([plugins.md](plugins.md), PLUGIN-5) |
| The runtime's fillers | Fixed when the runtime began to run; one more was `Running` | A filler comes and goes at any time, and one that comes is asked each turn that its role is owed ([runtime.md](runtime.md), RUNTIME-6; [host.md](host.md), DISP-24) |
| An agent's tools | Read once, when every plugin was mounted | Read when each turn begins (ROLE-6) |

**A filler's fault is its own plugin's** (DISP-25, ROLE-13). An error that the retry policy does not name used to end the runtime's run. Under the kernel it now fails the plugin that gave the filler, and no other: the runtime withdraws the filler and runs on, and the turn is asked when the role has a filler again. The paper does not cover an error at the time of a request, so this part is Tinderbox's own design.

**What is not done.** The app's middleware is still an ordered chain in the order of mounting, which the paper names as a service that does not commute. The stream of the log still ends when the runtime itself is replaced (Kindling's friction note 022).

## Firebox 0.4.0: each plugin runs its own transitions (2026-12-05)

On Richard's "start with G1 and G2" and, after the shape was shown, "Yes, build it" ([the shape](firebox-fiber-lifecycle.md)). Firebox's lifecycle is now the state machine of the Cordis paper's Algorithm 5: a plugin is inactive, loading, active, unloading or failed, and it runs its own transitions as a task. The lock over the whole kernel is gone.

**What changed for Tinderbox.** A start no longer refuses a plugin that cannot be mounted: the plugin is failed or waits, and the others are mounted. Fifteen tests expected a wrong deployment to refuse the start. They now make a strict start, `Kernel.start(strict=True)`, or call `check()` for a missing provider, and nine rules in the documents say so. A deployment in which every plugin must be mounted is run with `python -m firebox run --strict` ([plugins.md](plugins.md), "A wrong deployment"). No source file of Tinderbox changed; Kindling's plugin and page took the new names.

## How decisions are kept

Claude's choice, for Richard to change: this note is the record of decisions, as in flint-lang, with his words and the date. There is no folder of decision records yet.

**Changed 2026-12-02 (Richard):** "under `./docs/contributing/decisions/` I want an ADR discipline with a `template.md`". From now a decision that is worth defending later is a record there, by his template: usually a no, written after the decision, half a page, with what would reopen it ([contributing/decisions/](contributing/decisions/index.md)). What is in this note stays here and is not written again as records.
