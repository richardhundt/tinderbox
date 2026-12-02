# Founding note

Written 2026-12-02 from a design conversation between Richard and Claude, held on 2026-12-01 and 2026-12-02 in a session of the platform repository. It is the starting point for work here, so that nobody needs that transcript.

- Where a line says **Richard**, it is his decision or his words.
- Where it says **proposed**, it is Claude's, and Richard has not confirmed it item by item.
- Where it says **argued**, nobody has proved it or run it.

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
6. The bridge from the host's log to the knowledge base.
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

## How decisions are kept

Claude's choice, for Richard to change: this note is the record of decisions, as in flint-lang, with his words and the date. There is no folder of decision records yet.

**Changed 2026-12-02 (Richard):** "under `./docs/contributing/decisions/` I want an ADR discipline with a `template.md`". From now a decision that is worth defending later is a record there, by his template: usually a no, written after the decision, half a page, with what would reopen it ([contributing/decisions/](contributing/decisions/index.md)). What is in this note stays here and is not written again as records.
