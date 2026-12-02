# Founding note

Written 2026-12-02 from a design conversation between Richard and Claude, held on 2026-12-01 and 2026-12-02 in a session of the platform repository. It is the starting point for work here, so that nobody needs that transcript.

- Where a line says **Richard**, it is his decision or his words.
- Where it says **proposed**, it is Claude's, and Richard has not confirmed it item by item.
- Where it says **argued**, nobody has proved it or run it.

## In one paragraph

Tinderbox runs the protocols of flint-lang in practice, and it is small. A tinderbox holds flint, steel and tinder: what is needed to make fire, in one small box. A host keeps the record of each agent durable in a log. Role fillers propose messages, and the engine of flint-lang decides. A knowledge base stands alone behind one gate. It is the useful part of the platform, built again with the coupling taken out. Nothing is built yet.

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

## What is left out

Not built unless Richard asks for it: a second plane in another language; a database that every component shares; a bi-temporal model; a control plane of declared resources; the ontology life cycle; an agent runtime, model providers and tools of our own; the Studio; the Rete rules engine; every upload made into a PDF; A2A and AG-UI.

## What is kept from the platform

Learned there, and carried over as principles: the log comes first and every other store follows it; a filler proposes and the engine decides; a protocol is known by its hash and loaded only with a safe verdict; one gate; fail loud.

## Open, in the order they block work

1. **The name of the package and its layout.** flint-lang's distribution is `flint`, a namespace with no module at the top. Claude's lean: the distribution `flint-lite`, and one import package for each piece, so that no piece can import another by accident. **Built that way on 2026-12-02, as Claude's choice:** Richard was asked with the first step and answered "Yes, build the log", with no word on the name. The distribution was `flint-lite`; the pieces were packages under `flint_lite`, which had no module at the top; a test holds that no piece imports another (`tests/test_pieces.py`). It is his to change, and a rename now touches one package. **Richard, later the same day: "Yeah, we'll change the name. I can't think of one yet. Any ideas?"** Claude offered Tinderbox (its lean), Hearth, Firesteel, Chert and Ember, none checked for a clash. **Decided by Richard the same day: "Tinderbox it is."** Applied at once: the distribution is `tinderbox`, the pieces are packages under `tinderbox`, and the documents say Tinderbox. The layout is as it was: one package for each piece, no module at the top. Not checked: whether another project has the name. The form of an entry is named `host.entry/1`, without the project's name, so that a rename does not change what is in a log.
2. **One log or two.** The host's entries and the knowledge base's writes can be two streams, each owned by its component, with the bridge between them. Or one log for a tenant. Claude's lean: two streams, because the knowledge base is to stand alone.
3. **The form of an entry, of the envelope and of a receipt.** They are this project's data forms, and the pieces couple through them. The entry is built as Claude's choice (2026-12-02, [host.md](host.md)): a kind, a role, the seed and a sent message of flint-lang. The envelope is an object that the host keeps and does not read. The receipt is not designed.
4. **What a filler is handed beside its templates.** flint-lang's driver found that templates alone are not enough for every mapper: a role cannot see what it has sent.
5. **How a deployment says which facts an accepted message makes.** The platform had `project` blocks in a charter; flint-lang left them out.
6. **The statements of the gate**, and whether the host uses the same form.
7. **Transport between two hosts.** The first version can run every role on one host.
8. **Whether the platform's rules engine comes over** as a kind of role filler.
9. **The licence.** flint-lang is Apache-2.0.
10. **Where the repository lives.** It is a local repository with no remote.

## Order of work (proposed)

1. This repository, its principles and this note. Done, 2026-12-02; the principles wait for Richard.
2. The log: the port, and its SQLite implementation, tested alone. Done, 2026-12-02 (Richard: "Yes, build the log"); see "The log, built" below.
3. The host: records as folds of the log; submit and receive. The test: flint-lang's returns desk runs to done with function fillers, the process is stopped in the middle, and a new process ends the run from the log alone. Done, 2026-12-02 (Richard: "Yes, build the host"); see "The host, built" below.
4. Role fillers: a function, then a person's form, then a language model.
5. The knowledge base: facts, full-text search, reads with receipts, the gate, the REST surface. Tested alone, with no host.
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

**What is there.** `tinderbox.host`: `Host` (`openings`, `submit`, `enabled`, `receive`, `records`), and `hop` and `run` for fillers that are functions. `examples/returns-desk/desk.py` puts the log and the host together: five roles on one host, a log in a file. The charter and the protocol document there are copied from flint-lang at `0955ceb`.

**The step's test, run.** The returns desk runs in a process with two returns. The process is killed after its fourth message. A new process, with the log and nothing else, ends both returns: it begins none again, and each of the eight messages is in the log once as sent and once as received. A third process finds nothing to do.

**Also run.** 18 tests of the rules HOST-1 to HOST-17. Among them: two hosts with a log each, and the messages carried between them by hand, end with exactly the records that one host with every role has; a message that arrives before the one it reads from; a host that starts with a role more than before delivers what was waiting for that role; a log with two values for one parameter is refused. 65 tests in all, about 7 seconds. Pyright finds nothing. Two deliberate breaks of the host each fail tests (no delivery at the start: 1; one record for every role: 11).

**The main choice: one record for each role, also on one host.** flint-lang lets a caller keep the messages of several agents in one record, and says that this is not those agents with a record each: a role can send earlier there (the note of its section 9.3). Claude chose a record for each role, so that a role gets the same answers wherever it runs. The cost is two entries for a message between two roles of one host. It is Richard's to reverse; a host with one record is less code.

**What the peer model showed here.** No role's record alone says that a return is done, but for the customer's: the others have not seen each value. So "done" is not the host's answer. The example asks it of the log.

**Three open points that the build touched.** The entry (point 3) is settled as a choice. An append that depends on the end of the log is not added (see "The log, built"): the host checks the offset of each append and stops when another writer has the log, which finds a second writer and does not prevent one. The dependency on flint-lang is not declared in `pyproject.toml`, because the name `flint` on a package index is not ours; it is installed from its checkout.

**For flint-lang, not done there.** The host finds the record of a message by the values of its entry keys, in normal form, and makes that from three functions of the reference that the specification does not name. One function there, "the enactment of this message", would be the cleaner seam (tripwire 7 of this project: it would be a change in flint-lang, so it is raised and not made).

**Lines.** Source 518 (`host`), the example 178, tests 568, `host.md` 119. Changed: `tests/test_pieces.py` by one line. Nothing removed.

## How decisions are kept

Claude's choice, for Richard to change: this note is the record of decisions, as in flint-lang, with his words and the date. There is no folder of decision records yet.
