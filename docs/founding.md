# Founding design note

Written 2026-12-02 as the starting design record for this repository. It captures Tinderbox's initial design intent, architectural goals, peer-model analysis, open questions, original work plan, and the chronological build record from 2026-12-02 through 2026-12-05.

## Design intent

Tinderbox is a minimal, extensible runtime stack for executing charter Agent Interaction Language protocols in real-world applications. Like a physical tinderbox holding charter, steel, and tinder, it packages the essentials needed to get started in one small box: a host persists each agent's record in a durable log, role actors propose messages while the charter engine decides validity, and a standalone knowledge base sits behind a single access gate.

Practical application support includes two-phase propose-dispose execution, an agent loop, human-in-the-loop workflows, tools, access control, decision models, and agent knowledge management. Features outside core are meant to be straightforward to add via plugins (modeled on DeepSeek's Cordis), including extensions such as A2A, MCP, AG-UI, and transaction signing. [contributing/project-intent.md](contributing/project-intent.md) expands on this intent. The initial plugin kernel was built on 2026-12-02; see "The kernel, built" below.

## Names

| Name | Description | Location |
|---|---|---|
| charter | Protocol specification, pure engine, reference verifier, and Agent Interaction Language. Version 0.1, 2026-12-02 (called Spall until 2026-11-26). | `~/Code/charter` |
| the platform | The earlier prototype from which charter was extracted. Contains everything: two planes, one shared database, a control plane, a knowledge graph, an agent runtime, and a Studio UI. | `~/Projects/flint-platform` |
| Tinderbox | This project. Named `Tinderbox` on 2026-12-02; originally created as `flint-lite`, which the checkout directory retains. | `~/Code/flint-lite` |

## Architectural goals

Starting from a clean slate after the tightly coupled prototype, Tinderbox targets four structural properties:

- **Loose coupling across components.** Rebuild the useful core of the earlier platform without tight coupling between runtime planes, databases, and control layers.
- **Standalone knowledge base behind a single gate.** Keep the knowledge base loosely coupled with a single ACL layer in front of it, deployable behind a REST API. Target a lightweight default stack (SQLite with full-text search and plain timestamps rather than a bi-temporal data model).
- **Durable log as the source of truth.** Build the agent runtime around an append-only durable log that glues together the engine and the knowledge base, designed to support both single-node SQLite and distributed brokers such as Kafka.
- **Pure engine boundary.** Keep charter focused on protocol semantics, delegating encryption, authorization, transport, and agent integration to adapters and middleware.

## What charter provides

Read from charter at commit `0955ceb` (version 0.1), 2026-12-02: its README, principles, and specification sections 9.1 through 9.10.

| Fact | Source |
|---|---|
| Each agent maintains its own record of an enactment. No single place stores the entire enactment or imposes a global order. | README; founding note, "The peer model (2026-12-01)" |
| The engine consists of seven pure functions: `initial_record`, `enabled`, `decide`, `receive`, `apply`, `sent_message`, `done`. | `src/charter/engine/engine.py` |
| Every parameter is bound at most once in a record. Two records containing the same messages are equal regardless of arrival order. | `UNI-1`, section 9.10 |
| Messages may arrive late, out of order, or multiple times. Re-receiving a message yields `duplicate` without changing the record. | `RCV-5`, section 9.9 |
| A caller that persists accepted outcomes can reconstruct the record by applying them in any order. | note on `ENG-2`, section 9.5 |
| Single deployment requirement: each agent must send from one copy of its own record. | principle 3 |
| A caller hosting multiple agents may store their messages in a single shared record, making messages between them visible immediately. This differs semantically from per-agent records because a role can send earlier than it could in isolation. | README; note on section 9.3 |
| The engine is agnostic to sender identity, transport, and record storage. | section 2 |
| Loaders must reject any protocol document without a safe verification verdict. | `CONF-4` |

## Initial architecture

```text
 role actors                      host                          consumers of the log
 ────────────                      ────                          ────────────────────
 rule (a function) ─┐                                            ┌─ transport to other hosts
 language model    ─┤ transaction ┌─────────────────────┐ entry  ├─ bridge to the knowledge base
 person (a form)   ─┼───────────▶ │ charter's engine │ ─────▶ ├─ effects (mail, payment, a tool)
 service           ─┘             └─────────────────────┘ (log)  └─ "done" changed, wake a role
      ▲   templates, for one role        │
      └──────────────────────────────────┘
      │ reads, through the gate
      ▼
 knowledge base: SQLite and full-text search, behind one gate, over REST
```

| Component | Responsibility | Depends on |
|---|---|---|
| Engine | charter as a library. | nothing |
| Log | Durable append-only entry stream with three port operations: append, read from offset, subscribe. | nothing |
| Host | Maintains records for local agents by folding log entries through `apply`. Passes actor transactions to `decide` and remote messages to `receive`. Enforces who may submit as a role. | engine, log |
| Role actor | Implements one role: receives templates, returns one transaction or nothing. | template schema |
| Knowledge base | Stores facts with full-text search. Returns rows alongside a read receipt. | fact and receipt schemas |
| Gate | Single policy point deciding what a principal may read or write in the knowledge base. | knowledge base data |
| Bridge | Log consumer that projects protocol entries into knowledge base facts through the gate. | entry and fact schemas |
| Registry | Maps protocol hashes to documents and roles to actors. In lite: files. | protocol document format |

### What the peer model changes

An earlier sketch (2026-12-01) assumed a host that globally sequences an enactment's transactions into one shared enactment log, reflecting charter as of 2026-11-30 before the peer model. Adopting the peer model on 2026-12-01 eliminated the global sequencer:

- No global ordering is needed. A host maintains a log for the agents it hosts, and no host holds the whole enactment unless it runs all roles.
- Incoming messages apply in any order (`UNI-1`). The only sequencing required is per-record sends: decide each send against the current record and append it before deciding the next (charter principle 3).
- At-least-once delivery suffices in both the log and inter-host transport because duplicates are idempotent (`duplicate`).
- Kafka needs no single-writer partition constraint for received messages, while remaining well suited as both the log and inter-host transport.

### The log

- An **entry** pairs an accepted engine outcome with an opaque envelope. The envelope holds metadata the engine ignores: submitting actor, timestamp, read receipts, and later cryptographic signatures.
- Records are not stored as primary truth; they are projections built by folding an agent's enactment entries through `apply` (optionally cached by the host).
- **Appending to the log is the only synchronous write.** Every other store can be discarded and rebuilt from the log.
- **Logical time is the log offset.** While wall-clock timestamps suffice for human display, log offsets provide a strict total order that wall clocks cannot guarantee. Entries may still include wall-clock timestamps for display.
- First implementation: single-node SQLite log. Second implementation of the same port: Kafka for multi-process deployments.

### Role actors

- An actor receives message templates for its role rather than a raw record (matching charter's driver/mapper boundary).
- Actors propose at most one transaction and perform no external side effects; world effects happen asynchronously in log consumers after the entry is committed.
- Planned actor types: deterministic Python functions; LLMs using charter's JSON Schema constrained output; human forms generated from the same schema; external services.
- The host is agnostic to which actor type backs a role.
- **Revision (2026-12-02):** rather than delegating the agent loop to an external SDK, Tinderbox owns the agent loop and ships provider plugins while keeping model invocation behind a clean function seam. See "The actors, in part" below.

### The knowledge base

- SQLite with FTS5; no bi-temporal model.
- **Initial proposal (later revised): file as a projection.** Each knowledge-base write would be logged, and the SQLite file materialized from those entries, with historical queries ("as of offset N") replaying the log up to N into a scratch file. (This internal log was dropped before implementation; see "The knowledge base, built".)
- Reads return rows plus a **receipt** (query, file offset, and result hash), which the host attaches to the envelope of the actor's subsequent transaction so audits can prove what the role saw when deciding.
- Trade-offs accepted for lite: no separate valid-time ("true on date X") vs. knowledge-time ("known at offset N"); no read-your-own-writes within a single transaction (callers wait until the projection reaches offset N); slower historical queries.
- **The knowledge base never changes protocol enablement.** Only the record determines what a role may send; actors query the knowledge base solely to choose parameter values.

### Access control: three separate questions

| Question | Owner |
|---|---|
| What may a principal read or write in the knowledge base? | The gate. |
| Who may submit a transaction as a role? | The host (charter leaves sender authentication to the caller). |
| What may a role see inside an enactment? | The protocol: templates expose only values the role has observed. |

Initial direction (undesigned at founding): a shared policy statement format pairing an action with data for the first two questions.

### Deployment layout (originally one directory per tenant)

The initial sketch gave each tenant its own log and knowledge-base file, eliminating tenant columns and query filters.

**Revision (2026-12-02):** multi-tenancy is not a core requirement for Tinderbox. There is no built-in tenant concept: a deployment is a single directory containing its store files, and anyone wanting isolation runs separate deployments (or composes tenant isolation via kernel plugins). What remains true: no row has a tenant column and no query carries a tenant filter.

## Explicitly out of scope

Out of scope for core: a second runtime plane in another language; a shared database across components; a bi-temporal data model; a declarative resource control plane; ontology lifecycle management; Studio UI; converting every upload to PDF; A2A and AG-UI.

**Revision (2026-12-02):** A2A, MCP, AG-UI, transaction signing, and similar integrations stay out of core and are positioned as plugins.

**Revision (2026-12-02):** this list originally excluded an owned agent harness, model providers/tools, and a Rete rules engine. Because Tinderbox serves as an agent harness and logic roles may optionally use a Rete engine, neither is excluded. See "The actors, in part".

## Carried over from the platform

Principles retained from platform experience: the log is primary and every other store is derived; actors propose while the engine decides; protocols are addressed by hash and loaded only with a safe verdict; single access gate; fail loud.

## Open questions (in blocking order)

1. **Package name and layout.** charter uses distribution `charter` as a namespace package with no top-level module. Initially built on 2026-12-02 as `flint-lite` with one subpackage per component under `flint_lite` (enforced by `tests/test_components.py`), then renamed the same day to distribution `tinderbox` with subpackages under `tinderbox` and no top-level module. Entry schemas use `host.entry/1` (without the project name) so renames never invalidate logs.
2. **One log or two.** Host entries and knowledge-base writes could be two independent streams connected by the bridge, or one combined log. **Settled 2026-12-02:** the knowledge base has no internal log—where source-of-truth lives is a broader system design question that the knowledge base does not own.
3. **Schemas for entries, envelopes, and receipts.** These data contracts are the only coupling between components. Built on 2026-12-02 ([host.md](host.md)): `host.entry/1` contains `kind`, `role`, `seed`, and a charter sent message; `envelope` is an opaque object stored unread by the host; receipts remain undesigned. A second schema, `host.turn/1`, records parked and released turns in the log (2026-12-02).
4. **What an actor receives besides templates.** charter's driver revealed that templates alone hide what a role previously sent. **Settled 2026-12-02:** an actor receives its role's record alongside enabled templates (chosen over templates-only and record-plus-ordered-messages). Because the host maintains per-role records containing only sent and received messages, the record exposes nothing the role has not seen. Implemented the same day as a `Turn` ([actors.md](actors.md)).
5. **Declaring message-to-fact projections.** The platform used `project` blocks in charters, which charter omitted.
6. **Gate policy format** and whether the host shares it. **Design settled 2026-12-02:** protocol roles double as gate roles; grants pair `noun:verb` scopes with ontology types; the gate knows no principals (handled by an outer identity layer); it is purposefully scoped to working with protocols rather than acting as a general-purpose IAM system, with non-protocol scopes as a convenience. Own-data access was deferred because it leads toward row-level access control. **Built 2026-12-02** for the knowledge base; see "The gate, built" below and [gate.md](gate.md). Still open: sharing the format for host submit permissions, and own-data access. **The outer principal layer was also built 2026-12-02:** [identity.md](identity.md), behind the knowledge server ([server.md](server.md)).
7. **Inter-host transport.** Initial versions can co-locate all roles on one host.
8. **Porting the platform's rules engine** as a role actor.
9. **License.** charter uses Apache-2.0.
10. **Remote repository.** Currently local-only with no remote configured.

## Order of work

1. Repository setup, principles, and this founding note. Done 2026-12-02.
2. Log port and SQLite implementation, tested standalone. Done 2026-12-02; see "The log, built".
3. Host: log-folded records, submit, and receive. Verification: run charter's returns desk with function actors, kill the process mid-enactment, and finish from the log alone in a fresh process. Done 2026-12-02; see "The host, built".
4. Role actors: function, human form, and LLM. Turn structure and human form done 2026-12-02. LLM agent harness built and rebuilt on Pydantic AI the same day; see "The agent harness, built twice". Decision-model actor done 2026-12-02; see "The decision actor, built".
5. Knowledge base: ontology-validated entities and relationships, filtered listing, trigram search, and REST API, tested without a host. Done 2026-12-02; see "The knowledge base, built". Scope narrowed beforehand to omit an internal log, receipts, and gate. Gate built separately 2026-12-02; see "The gate, built".
   Knowledge server (added outside the original sequence): done 2026-12-02; see "The knowledge server, built".
   Kernel, knowledge tools, and runtime (also added outside the original sequence): done 2026-12-02 and 2026-12-03; see their sections below.
6. Bridge from the host log to the knowledge base. Done 2026-12-03; see "The bridge, built".
7. Kafka log implementation and inter-host transport.

Each step produces a standalone working component.

## The log, built (2026-12-02)

Rules and rationale live in [log.md](log.md).

**What was built.** `tinderbox.log`: the log port (`append`, `read`, `end`, `wait`), a generic `follow` iterator built over the port, a single-file SQLite implementation, and a JSONL CLI. Imports only the Python standard library.

**Verification.** 47 tests (~6 s) covering every rule in `log.md` against the SQLite log, database-level immutability constraints, and CLI invocations in separate subprocesses. Verified durability across process kill, cross-process `follow`, and concurrent appends from three processes and four threads returning exact offsets. Pyright passed cleanly.

**Design choices.**

| Choice | Rationale |
|---|---|
| Single ordered sequence with no partitions or keys | "Time is the offset" requires a single total order; maps to a single-partition Kafka topic. |
| Entries are opaque JSON values unread by the log | Keeps the log completely decoupled from outcomes, envelopes, and other packages. |
| Four port methods (`append`, `read`, `end`, `wait`) with `follow` implemented once | Readers need `end` to report current offsets, and alternative backends should not duplicate `follow`. |
| Reject non-JSON values without silent Python coercions (e.g., tuples to lists or numeric dict keys) | Guarantees round-trip equality between written and read entries. |
| Separate `create` and `open` functions | Prevents typos in paths from silently creating empty logs. |
| Database triggers reject updates and deletes | The log is the source of truth and external tools may open the SQLite file directly. |
| Synchronous API (no `asyncio` methods) | Local SQLite calls are fast; async hosts can wrap them in threads. |
| No compare-and-append or multi-entry batch appends | Not needed yet; deferred until the host implementation proves a need. |
| `synchronous = FULL` without `fullfsync` | See durability note below. |

**Durability trade-off.** Entries survive process crashes. On macOS, power-loss durability requires SQLite's `fullfsync`, which increases append latency from 44 µs to 3.45 ms (measured locally); on Linux, `synchronous = FULL` already flushes to disk. The default keeps `synchronous = FULL` without `fullfsync` and documents the trade-off in `log.md`.

**Lines.** 369 source, 492 tests, 74 `log.md`, 26 `pyproject.toml`. Nothing removed (initial code).

## The host, built (2026-12-02)

Rules, entry schema, choices, and limits live in [host.md](host.md).

**What was built.** `tinderbox.host`: `Host` (`opening`, `submit`, `turns`, `receive`, `records`; `opening` and `turns` were named `openings` and `enabled` until the actors were built), plus `hop` and `run` helpers for function actors. `examples/returns-desk/desk.py` wires five roles on one host backed by a file log, using the returns-desk charter and protocol copied from charter at `0955ceb`.

**Step verification.** Ran the returns desk with two returns, killed the process after the fourth message, and started a fresh process with only the log file: it finished both returns without restarting either, recording each of the eight messages once as sent and once as received. A third process found no remaining work.

**Test suite.** 18 tests for HOST-1 through HOST-17, including: two separate hosts manually exchanging messages producing records identical to a single combined host; out-of-order arrivals; a restarted host adding a new role and delivering queued messages; rejecting logs with conflicting parameter bindings. 65 tests total (~7 s); pyright clean. Two mutation checks failed tests as expected (skipping startup delivery: 1 failure; sharing one record across roles: 11 failures).

**Key choice: one record per role even on a single host.** charter allows sharing one record across co-located agents, while noting this changes semantics because a role can send earlier (specification section 9.3 note). Tinderbox uses per-role records so behaviour is identical whether roles share a host or run separately, at the cost of two log entries per local message (a shared-record host would be less code).

**Peer-model insight.** No single role's record shows that a return is complete except the customer's, because other roles have not observed every parameter. "Done" is therefore not a host method; the example derives it from the log.

**Open questions touched.** Entry schema (question 3) settled. Compare-and-append was not added to the log: instead, the host checks each returned offset and aborts if another writer intervened (detects concurrent writers without locking). `charter` is omitted from `pyproject.toml` dependencies because the PyPI name is not ours; it is installed from the local checkout.

**Proposed charter improvement (not made there).** The host computes a message's enactment key by combining three unspecified reference functions. Adding a single function there ("the enactment of this message") would provide a cleaner seam (raised rather than changed per tripwire 7).

**Lines.** 518 source (`host`), 178 example, 568 tests, 119 `host.md`, +1 line in `tests/test_components.py`. Nothing removed.

## The actors, in part (2026-12-02)

Turn schema, human-form rules, and subsequent requirements live in [actors.md](actors.md).

**Design decisions before implementation:**

- **Turn payload:** an actor receives its role's record alongside enabled templates (chosen over templates-only or record-plus-ordered-messages).
- **Model invocation seam:** model calls are plugged in behind a clean function seam rather than hard-wired into the host.

**What was built.** The host produces a `Turn` pairing a role's enabled templates and its record for one enactment (`Host.turns`, `Host.opening`). `tinderbox.actors` adds an HTML form actor that renders turns and parses submissions into transactions. `examples/returns-desk/counter.py` serves the desk with one human role over HTTP.

**Verification.** 74 tests total (~7 s); pyright clean. Manually verified over HTTP: a human approved and refunded a return while functions filled the remaining roles; submitting an invalid amount returned the engine's rejection without writing to the log.

**Direction change during build: Tinderbox is an agent harness.** An initial draft used a single-request LLM actor taking a raw model-call function. Because two-step dispatch with constrained decoding is mandatory, Tinderbox owns the agent loop and ships LLM provider plugins (supporting standard OpenAI-compatible servers such as vLLM, SGLang, and llama.cpp, `/v1/systemone` decision models for logic agents, and optionally a Rete rules engine), while keeping model invocation behind a clean seam.

This reverses two day-one assumptions (noted inline above): that Tinderbox would outsource the agent runtime and treat actors as thin adapters. What still holds: model invocation remains a clean seam, and actors only propose while the engine decides.

The single-request actor was discarded rather than committed because it lacked an agent loop. [actors.md](actors.md) documents the platform's two-step design and remaining open details.

**Lines.** +248 `actors`, +51/-31 `host` (for turns), +162 `counter.py`, +428 `tests/actors`, updated `tests/host` for renamed methods, +116 `actors.md`.

## Dispatch by the log, built (2026-12-02)

Dispatch seam decisions (full details in [actors.md](actors.md)):

| Topic | Decision |
|---|---|
| Actor seam | A function taking a turn and returning a filled template. |
| Two-phase work and decide | Internal to the LLM handler only—prevents the model from returning prose that fails to advance the protocol. Tools are read-only so all state transitions go through the log. |
| Decision models | Restricted to choosing among options, so outputs are ontology-defined enumerations following the platform's ontology schema. |
| Dispatch trigger | Event-driven over the log, not polled. |
| Throttling runaway roles in the dispatcher | No; runaway protocols are the protocol author's responsibility rather than throttled in core dispatch. |

**What was built.** `tinderbox.host.Dispatcher`: follows the host's log and dispatches a role's actor whenever an entry updates that role's record and leaves at least one message enabled. Added `Host.turn` for single-enactment turns. Removed polling helpers `hop` and `run`, updating both examples to use `Dispatcher`.

**Verification.** 85 tests total (~9 s); pyright clean. 12 tests for DISP-1 through DISP-12 ([host.md](host.md)), verifying: an unbounded self-pinging role is dispatched repeatedly (8 times in test); a restarted dispatcher catches up on waiting roles; an actor returning nothing is dispatched once; crash-recovery still passes. Two mutation checks each failed a test (re-dispatching on every entry without tracking last dispatch; skipping self-triggered turns).

**Decision-model research.** Investigated "System One" decision models and `/v1/systemone`, inspected llama.cpp server docs, and verified a test request against a local decision-model endpoint; findings are recorded in [actors.md](actors.md).

**Lines.** +158 `dispatch.py`, -58 `drive.py`, added `Host.turn`, +266 `test_dispatch.py`, removed `run` test from `test_host.py`.

**Not yet built:** LLM agent handler with OpenAI chat-completions provider, decision-model handler, and dispatch rate/cost limits.

## The agent harness, built twice (2026-12-02)

**First build (discarded).** Used only the standard library: `agent(...)` built from nested closures, inline prompt strings, and a custom `tinderbox.providers` module for chat completions. Passed 106 tests and completed four returns against a local model endpoint, but was rejected before commit for four architectural reasons:

- **External dependencies are acceptable.** Unlike the pure charter reference engine, Tinderbox does not aim for zero external dependencies; FastAPI, Pydantic, and Pydantic AI are standard tools suited to the runtime stack.
- **Prompts must be customizable.** Inline prompt assembly forced editing source code to adjust prompts.
- **Object-oriented structure and standard providers.** Prefer an object-oriented structure built on established provider libraries rather than nested closures and a hand-rolled OpenAI-compatible client.
- **First-class async.** Async should be the primary model—calling synchronous functions from coroutines is straightforward, whereas the reverse is not.

Updated principle 10 accordingly (and principle 5, which previously stated actors never see records).

**Second build.**

| Component | Description |
|---|---|
| `tinderbox.actors.AgentActor` | Class built on Pydantic AI using two runs: `work` and `decide`. Pydantic AI handles the agent loop, tools, retries, usage limits, and model backends; `AgentActor` adds turn prompts, charter JSON Schema constrained output, engine validation, and disabling tools during `decide`. Each step is an overridable method. |
| `tinderbox.actors.Prompts` | Six Jinja templates in a directory, each exposed as an overridable method so deployments can customize individual templates, folders, or methods. |
| `tinderbox.providers` | Removed; replaced by Pydantic AI's built-in OpenAI-compatible and other model providers. |
| `Dispatcher.run` | Converted to an async generator supporting both async and sync actors (DISP-14) and reporting failed turns alongside outcomes (DISP-13). |
| `examples/returns-desk/agent_desk.py` | Returns desk running an LLM at `support` with two tools. |

**Verification.** 100 tests total (~10 s); pyright clean. 13 tests for AGENT-1 through AGENT-13 (including one against a local HTTP test server) plus DISP-13 and DISP-14; 8 mutation checks each failed a test. Manual run against a local model endpoint completed four returns with zero failed turns (details in [actors.md](actors.md)). Numbers reflect this build before the next section updated DISP-13 and AGENT-13.

**Dependencies added.** `pydantic-ai-slim[openai]` (MIT), `jinja2` (BSD), and `pytest-asyncio` for tests. No GPL dependencies.

**Not yet built:** decision-model handler (using Pydantic AI's `/v1/systemone` model), model-decision receipts, and an async server for the human-form example.

## Retry and escalation, built (2026-12-02)

**Failure taxonomy and recovery model.** Turn failures split into two classes: **transient** failures (retried under policy) and **permanent** failures (parked and escalated to an operator). Tripped model usage limits are classified as **transient** rather than permanent because LLMs are non-deterministic—even at temperature 0, two runs of the same turn produced 70 tool calls once and completed cleanly the next time.

**What was built.**

| Component | Description |
|---|---|
| `tinderbox.host.RetryPolicy` | Classifies exception types as transient vs. permanent, sets max attempts, and configures backoff delays. |
| `Dispatcher(policy=, escalate=)` | Retries transient failures with backoff; parks permanent failures and exhausted transient failures by logging a turn entry and calling `escalate`. Exposes `parked()` and `release(...)`; `run` stays alive while retries are pending. |
| `tinderbox.actors.TRANSIENT`, `PERMANENT` | Agent-harness exception tuples ready to pass into `RetryPolicy`. |
| `AgentActor.work` | Fails the turn if a limit halts the model before any tool call or output; otherwise proceeds to `decide` using whatever context was gathered. |

**Verification.** 111 tests total (~10 s); pyright clean. Covers DISP-13, DISP-15 through DISP-22, HOST-18, HOST-19, AGENT-4, AGENT-13, and AGENT-14 ([host.md](host.md), [actors.md](actors.md)); 21 mutation checks each failed a test. Manual test: an unreachable endpoint parked the turn, persisted across restart, and completed the return once the endpoint returned with `--release`; a nonexistent path on the local model endpoint parked on the first attempt.

**Logging parked turns.** Parked and released turns are persisted to the log as `host.turn/1` entries (rather than kept only in dispatcher memory) so restarted dispatchers skip parked turns and re-notify operators.

**Design choices.** Pending retry timers are in-memory only; operator escalation uses a deployment-supplied callback with at-least-once semantics; `RetryPolicy` has no external library dependency.

**Not yet built:** out-of-process turn release, and log entries for intermediate retryable failures.

## The decision actor, built (2026-12-02)

**What was built.**

| Component | Description |
|---|---|
| `tinderbox.actors.DecisionActor` | Built on Pydantic AI's `DecisionModel`: issues one request per turn asking which message to send and which value to pick for each parameter, then submits the chosen message. Restricted to enumerations and Booleans (roles requiring other types are rejected at construction). Picks below a confidence threshold raise `Unsure`. |
| `ontology=` | Uses the platform's ontology format (`enumerations` with per-value descriptions), matching an enumeration to a protocol parameter when their value sets match exactly. |
| `tinderbox.actors.ModelActor` | Shared base class for `AgentActor` and `DecisionActor`; `model.py` holds shared error types and transient/permanent lists (`Undecided` is permanent). |
| Three prompt templates | `state`, `choose`, and `value`, customizable like the other templates. |
| `examples/triage/` | Ticket-triage charter suitable for a decision model, its ontology, and five sample tickets. |

**Verification.** 122 tests total (~10 s); pyright clean. 11 tests for DEC-1 through DEC-11 ([actors.md](actors.md)), including one over local HTTP; 11 mutation checks each failed a test. Manual run against a local decision model triaged five tickets in 4 seconds to appropriate queues/reasons; raising the confidence threshold to 0.9 parked three of the five.

**Finding during implementation.** Pydantic AI's automatic agent-output mapping rejected the transaction JSON Schema, so `DecisionActor` invokes `model.decide` directly using questions rendered from templates.

**Future idea (not yet pursued).** Using Pydantic and Python's `Protocol` to describe a Charter protocol entirely in Python via type annotations (e.g., `pydantic-ai-protocols`), runnable by the engine. Representing each message as a Pydantic model would allow Pydantic AI's native output mapping to serve both LLM and decision actors, shrinking both implementations.

**Not yet built:** continuous/scale values, hybrid functions filling non-enum parameters, and probability receipts.

## The knowledge base, built (2026-12-02)

Design review reshaped several parts of the initial sketch; [knowledge.md](knowledge.md) records the full specification and rationale.

| Initial sketch | Adopted design and rationale |
|---|---|
| Typed triples / SPO store | EAV + link table, accepting the single trade-off of flat scalar attribute values. |
| Relying on SQLite's untyped column affinity | Added a `Store` port with distinct typed columns for text and numbers so production deployments are not tied to SQLite. |
| Internal knowledge-base log projecting into SQLite | Built with no internal log: where source-of-truth lives is a broader system design question that the knowledge base should not own (avoiding reinventing a WAL). |
| Schema-less values without an ontology | The ontology serves as the schema, validating entity and relationship reads/writes without projecting the ontology into fixed table-per-type DDL. |
| Embedding the gate inside the knowledge base | Separated the gate into its own package so the log, access rules, and knowledge base are each independently replaceable stores in separate files. |
| Whole-word full-text search | Case-folded trigram search to avoid stemming and language-specific tokenizers. |
| Custom query filter list | Evaluated off-the-shelf PostgREST libraries; finding no suitable Python package, ported the platform's PostgREST query parser. |

Multi-tenancy was also explicitly excluded from core requirements (recorded under "Deployment layout" above).

**What was built.** Package `tinderbox.knowledge`: platform-format `Ontology`; `KnowledgeBase` (`put`, `patch`, `delete`, `get`, `find`, `link`, `unlink`, `links`, `neighbours`, `search`, and atomic batch `apply`); `Store` port and `SqliteStore` (three tables plus a trigram index in its own file); the ported PostgREST parser and ontology query compiler; and `api.create_app(view)` on FastAPI.

**Verification.** 165 tests total (~11 s); pyright clean. 43 new tests covering ONT-1–4, KB-1–9, FIND-1–8, SEARCH-1–6, STORE-1–8, and REST-1–8; 18 mutation checks each failed a test. No model or network calls.

**Lines.** 1,590 source across 9 files (including 350 lines of ported parser), 762 tests across 5 files, 205 `knowledge.md`.

**Dependencies added.** `fastapi` (MIT), `pydantic` (MIT, already pulled in by Pydantic AI), and `httpx` (BSD) for tests.

**Not yet built:** the gate (built later the same day below), the log-to-KB bridge, alternative stores, history/audit, and agent tools connecting to the knowledge base.

## The gate, built (2026-12-02)

Design decisions live in [gate.md](gate.md): protocol roles double as gate roles, scopes take the form `noun:verb`, the gate knows no principals, and it is intentionally scoped to protocol access rather than acting as a general-purpose IAM system.

**What was built.** Package `tinderbox.gate`: `Scopes` (checks whether an action is permitted on a noun); `Gate` (tracks active protocol roles and their granted scopes); `GrantStore` port and `SqliteGrantStore` (one table in its own file); and `Gated` (wraps a knowledge base behind scope checks with the same methods).

**Tripwire 2 check (no violation).** `Gated` wraps another component without importing it, relying only on the knowledge base's data shape (`KnowledgeBase` and `Gated` satisfy the same interface without importing each other). The trade-off (documented in [gate.md](gate.md)) is `Any` typing on pass-through values.

**Verification.** 190 tests total (~11 s); pyright clean. 25 new tests covering SCOPE-1–3, GATE-1–7, GRANT-1–5, and VIEW-1–9. Of 26 mutation checks, 24 failed tests immediately, one was a no-op (re-writing an identical grant), and one uncovered a missing assertion (now added). No model or network calls.

**Lines.** 549 source across 6 files, 568 tests across 6 files, 144 `gate.md`.

**Dependencies.** None added (charter for protocol roles).

**Not yet built:** own-data access (deferred); principals, sign-in, and keys (outer layer); host reuse of gate grants; HTTP API or CLI for grants; property-level scopes; agent tools reading the knowledge base. (Principals, sign-in, and HTTP/CLI grant management were added later the same day in the knowledge server below, where `Gated` moved out of the gate package.)

## The knowledge server, built (2026-12-02)

Built a standalone knowledge database with persistent ontology storage, an authentication layer, and a REST surface ([server.md](server.md)).

| Initial sketch | Adopted design and rationale |
|---|---|
| `Gated` inside `tinderbox.gate`, duck-typing knowledge-base attributes | Moved `GatedKnowledge` into `tinderbox.service` with proper types so `tinderbox.gate` knows nothing about the knowledge base. |
| One server class using FastAPI `Depends` on its methods | Split into two packages for separation of concerns: a transport-agnostic service component (`tinderbox.service`) and a thin HTTP layer (`tinderbox.rest`) using FastAPI DI and `lifespan` wiring. |
| `tinderbox.knowledge`'s own FastAPI app taking a `view` | Removed as insufficient and insecure as a standalone HTTP layer; all routes live in the HTTP surface behind bearer tokens. |
| Random opaque tokens in a store and JSON login (avoiding a JWT dependency) | Rebuilt on FastAPI's standard OAuth2 + JWT building blocks (`OAuth2PasswordBearer`, `OAuth2PasswordRequestForm`, PyJWT, and pwdlib). |

**Tripwire 2 restated.** Three package tiers: *components* import no other Tinderbox package and own their stores; *services* compose components without owning stores or knowing HTTP; *surfaces* expose services to callers without business logic. No upward imports (`PRINCIPLES.md` and `tests/test_components.py` enforce this).

**What was built.**

| Package | Tier | Summary |
|---|---|---|
| `tinderbox.knowledge` | Component | Updated: stores ontology persistently, loads it via `KnowledgeBase(store)`, supports safe `replace`, HTTP module removed. |
| `tinderbox.gate` | Component | Updated: persists loaded protocol roles; `Gated` view removed. |
| `tinderbox.identity` | Component (new) | Principals with Argon2-hashed keys, role assignments, and per-role JWT tokens. |
| `tinderbox.service` | Service (new) | `KnowledgeService`, `GatedKnowledge`, admin actions behind three reserved nouns, single-directory deployment helper, and operator CLI. |
| `tinderbox.rest` | Surface (new) | FastAPI dependencies, three routers, error handlers, lifespan-wired app, and `python -m tinderbox.rest`. |

**Verification.** 219 tests total (~15 s); pyright clean. 94 tests across these five packages (39 knowledge, 17 gate, 10 identity, 16 service, 12 rest). Of 56 mutation checks, 55 failed tests immediately; one passed (a token missing a claim) and received a new assertion. Manual check: created a deployment from the CLI, served via uvicorn locally, authenticated via OAuth2 form, wrote and searched data, and verified 401 without a token. No model or network calls in automated tests.

**Lines.** +3,454/-778 across 54 files vs. previous commit (+1,740/-282 source, +1,334/-365 tests, +380/-131 docs/config; 219 `server.md`, 73 `identity.md`).

**Dependencies added.** `pyjwt` (MIT), `pwdlib` with `argon2-cffi` (MIT), `python-multipart` (Apache-2.0), `uvicorn` (BSD-3-Clause).

**Not yet built:** own-data access (deferred), host integration, agent tools reading through the service, HTTPS, audit trail, and alternative stores.

## The kernel, built (2026-12-02)

Built a Cordis-inspired plugin kernel with YAML configuration modeled on Cordis's root-plus-patch file format (`cordis.yml` paired with a sibling `cordis.patch.yml`): a YAML list of entries carrying `id`, optional `name`, and `config`, where patch entries matching an existing ID override its config and entries with a `name` add a plugin, keeping secrets out of files via environment-variable references.

**What was built.** Package `tinderbox.kernel`: `Plugin` (`needs`, `provides`, typed config, `mount`); `Context` (`get`, `provide`, `enter`, `defer`, `spawn`, all reverted on unmount); `Kernel` (resolves mount order upfront and unmounts in reverse); YAML deployment loader with ID-keyed patches; `python -m tinderbox.kernel plan` and `run`. Added plugins `knowledge-server`, `rest`, and `webserver` registered via entry points, `RestApp` for plugin route registration, and `examples/knowledge-server/` demonstrating a custom plugin.

**Key design points.** Components never import the kernel; Tinderbox builds its own kernel using entry points rather than `pluggy` (verified `pluggy` 1.7.0 lacks service injection, dependency ordering, teardown undo, and async support). Pre-send/pre-receive hooks in the host for signing/verification remained unbuilt.

**Verification.** 238 tests total (~16 s); pyright clean. 19 new tests covering KERNEL-1–8, CONFIG-1–7, and PLUGIN-1–4 (two serving over a local port). Of 35 mutation checks, 33 failed immediately and two received new assertions; two others initially hung because they deleted shutdown calls.

**Shutdown grace period (added the same day).** Investigating the two hanging mutation tests revealed that while neither was a deadlock (the mutations deleted shutdown triggers), the kernel waited indefinitely for stubborn tasks and uvicorn waited indefinitely for open connections. Unmounting now grants tasks a 10-second `grace` timeout before cancelling them (abandoning uncancellable tasks) and passes the same timeout to uvicorn. Eight more mutation checks all failed cleanly without hanging.

**Dependencies added.** `pyyaml` (MIT).

**Not yet built:** plugins for log, host, and actors; host send/receive hooks; live plugin replacement; plugin entry bundles; additional protocol extensions.

## The knowledge tools, built (2026-12-03)

Bridged the protocol and knowledge halves with a read-only agent toolset.

**What was built.** `tinderbox.tools`, a second surface over `KnowledgeService`: `KnowledgeTools`, a Pydantic AI toolset exposing five read-only tools (`types`, `get`, `find`, `search`, `neighbours`). Every call runs under the active turn's role and enforces its gate scopes; authorization refusals surface to the model as tool errors, and malformed queries trigger model retries. `examples/returns-desk/agent_desk.py --knowledge DIR` lets the `support` agent query the shop's knowledge base instead of hardcoded functions. Rules live in [tools.md](tools.md).

**Verification.** 246 tests total (~17 s); pyright clean. 8 new tests (TOOL-1–8), including one through `AgentActor`. Of 16 mutation checks, 13 failed immediately and 3 received new assertions. Manual run against a model completed four returns across 25 tool calls: the model called `knowledge_types` first and escalated the one refund over 200.00.

**Not yet built:** write tools (intentionally omitted), own-data access, a tools plugin (awaiting mountable host/runtime), and the bridge.

**Later the same day:** the tools plugin shipped alongside the runtime below.

## The runtime, built (2026-12-03)

Wired log, host, and actors into the plugin kernel via a dedicated runtime service.

**What was built.** `tinderbox.runtime`, Tinderbox's second service: `Runtime` creates a `Host` over a log for all configured protocol roles, registers role actors (`assign`), and runs `Dispatcher` until stopped; `Toolsets` manages tools offered to roles. Leaves the three underlying components untouched and owns no store. Added plugins `sqlite-log`, `runtime`, `RoleActor` plugins (`function`, `agent`, `decision`), and `knowledge-tools` (in `tinderbox.tools`). Added offline operator CLI commands `python -m tinderbox.runtime parked` and `release`. Added `examples/returns-desk/tinderbox.yml` and `deployment.py`. Rules live in [runtime.md](runtime.md).

**Kernel improvements.** Stopping now terminates all plugin tasks before unmounting any plugin (previously tasks stopped per-plugin, unmounting actor plugins while the dispatcher was still running). Also added `ctx.ready` (invoked after all plugins mount and before tasks start), base-class config type inference, `member("module:name")` config resolution, and plugin log output in `run` (documented under "Changed on 2026-12-03" in [kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md)).

**Deviations from the initial shape.** Agents are constructed once at `ctx.ready` using tools registered up to that point rather than reading tools per turn (prompts branch on whether tools exist, and nothing registered tools dynamically yet). Also added the two operator CLI commands, mount-time validation of tool roles against the gate, and `run` log output (all noted in [runtime.md](runtime.md)).

**Shutdown behaviour.** Stopping waits for an in-flight dispatch and cancels pending retry waits. Under the kernel, an in-flight dispatch gets the grace timeout before cancellation; a cancelled dispatch writes nothing and runs again on restart.

**Verification.** 268 tests total (~18 s); pyright clean. 22 new tests (RUNTIME-1–10, OFFER-1, ROLE-1–8, TOOL-9–10, KERNEL-9). Of 72 mutation checks, 67 failed immediately, 3 hit script timeouts due to unbounded test waits (now bounded), 1 received a missing assertion, and 1 revealed dead code (removed). Manual deployment run against a live model completed four returns and exited cleanly across 40 model requests, rejecting the worn item and escalating the >200.00 refund to finance.

**Consumer-owned offsets and CQRS state store (settled the same day).** At this point, the log tracked no consumers, the host scanned from offset 0 on startup (measured at 0.45 s for 9,336 entries / 1,000 completed returns), and the bridge would be the first consumer needing a persisted cursor. Comparing server-managed consumer groups against consumer-owned offsets settled on each downstream store tracking its own offset while the log remains stateless. For an append-only, full-retention log (no compaction) scaling to millions of entries under at-least-once delivery, consumer-owned offsets map cleanly onto Kafka (manual partition assignment plus `seek()` to the consumer's stored offset, with explicit `earliest`, `latest`, or offset-based positioning).

Avoiding full startup scans and unbounded memory growth motivated moving the host's folded enactment state from in-memory structures to a disk-backed CQRS read model (`StateStore` port in `tinderbox.host`, with `MemoryState` and single-table `SqliteState`). Each row stores the full per-role enactment record, send-readiness flag, and parked turn keyed by `(protocol, role, enactment)`, alongside a cursor mark (next offset + previous entry digest). (Terminology note: Tinderbox uses *entry* for log items and *record* for charter's per-role enactment state.) The host fetches single rows by key and updates state once per call after log appends, so restarts fold only the tail and crashes at any point recover cleanly; a store mismatched to the log is rejected rather than silently rebuilt (since that indicates log truncation). Because the server holds the single authoritative record, concurrent submissions from separate browser tabs immediately return `refused` on conflict, preserving charter's single-copy-per-agent invariant.

**Plugin boundary rule.** Rather than configuring the state store as a `runtime` setting, `StateStore` is provided by dedicated plugins (`sqlite-state`, `memory-state`). Any swappable component is modeled as a plugin providing a service, even when it has only a single consumer, keeping the architecture composable like a toolkit rather than a monolithic control plane.

**Lines.** +782 new (`tinderbox.runtime` and tools plugin), +110/-43 (`kernel` and `tinderbox.tools`), +1,161 new and +182/-9 tests, +183 example, +193 `runtime.md` and ~+130/-40 other docs.

**Not yet built:** HTTP surface for runtime (human forms and live parked-turn release), side-by-side protocol versions, inter-host transport, host send/receive hooks, and the bridge.

## The host's state store, built (2026-12-03)

Implemented following the CQRS state-store design and plugin boundary decision above.

**What was built.** In `tinderbox.host`: `StateStore` port, `Row` (full per-role enactment record, send-readiness flag, parked turn), and `Mark` (next log offset, previous entry digest, hosted roles, and `delivered` watermark for pending local deliveries). `MemoryState` remains the default when no store is passed; `SqliteState` persists rows in a single unsynced SQLite table. The host reads rows by key and writes state once per call after log appends; startup catches up from the mark and delivers any pending local sends. A mismatched store raises `StateDoesNotFit` rather than rebuilding silently. Added `host.record` for single-row lookups and updated `turns` to query only send-ready rows. Added `sqlite-state` and `memory-state` plugins providing `StateStore` (required by `runtime`) and `--state` on operator CLI commands. Rules live in [host.md](host.md), "The state".

**Deviations from the sketch.** Three discoveries during implementation: (1) `Mark` records the hosted role set so hosts sharing a log with different roles cannot reuse incompatible state files; (2) `Mark` adds a `delivered` offset so crashes between a send append and its local delivery still deliver on restart; (3) renamed port method `open` to `open_rows` to avoid colliding with `SqliteState.open(path)`.

**Verification.** 326 tests total (~22 s); pyright clean. 58 new or dual-backend tests (STATE-1–6, HOST-20–24, DISP-23, ROLE-9, plus running all host/dispatch tests on both backends), including a crash-injection test halting before every log append and state write and verifying identical final rows. Of 47 mutation checks, 45 failed immediately and 2 received new assertions. Pre-mutation testing caught a bug where opening a non-SQLite file raised a raw sqlite3 error instead of `NotAState`.

**Benchmarks (1,000 completed returns, 9,336 entries).** Startup with a warm state file reads 1 entry in 0.17 ms vs. 834 ms in-memory; steady-state cost is 157 µs/entry with SQLite state vs. 140 µs without; full rebuild from the log takes 0.90 s (~96 µs/entry). (In-memory startup rose from 0.45 s to 0.83 s because each row now precomputes send-readiness.) No live model run needed; TOOL-10 exercises the example deployment with `SqliteState`.

**Lines.** +337 new in `host`, ~+220/-100 in `host.py`, ~+70 runtime plugins/CLI, +577 new and ~+130 updated tests, ~+120 docs.

**Note on schema/ontology migrations.** Plugin teardown handles runtime state undo only (since teardowns run on every process shutdown, not just plugin removal). Backward ontology or schema migrations follow a different model—forward-only commits recorded in an append-only applied-steps log and executed via an explicit migrate command rather than at plugin unload time. Deferred for later.

**Not yet built:** non-SQLite `StateStore`, in-memory row cache, pruning finished enactment rows, and the bridge's knowledge-base cursor.

## The runtime over HTTP, built (2026-12-03)

Added an HTTP surface for human actors and live parked-turn release. With server-held records, concurrent conflicting submissions (e.g., from two open browser tabs) immediately return HTTP 409.

**What was built.** In `tinderbox.runtime`: `Runtime.acting(role)` (turns, opening turn, record, and `submit` tagging the sender in the envelope) and `Runtime.operating(role)` (listing and releasing parked turns for configured operator roles). In `tinderbox.rest`: `GET /turns`, `GET /opening`, `GET /record`, `POST /messages`, `GET /parked`, `POST /parked/release`, all behind per-role bearer tokens. Engine verdicts map directly to HTTP status codes: 201 `accepted`, 200 `duplicate`, 409 `refused`/`conflict`, 422 `malformed`. Rules live in [runtime.md](runtime.md), "Somebody from outside".

**Decoupled REST app.** `rest` now provides a bare app with only sign-in (requiring `Identity`); `knowledge-routes` and `runtime-routes` mount their respective routers onto it. `Identity` became a kernel service provided either by `knowledge-server` or standalone by the new `identity` plugin (`python -m tinderbox.identity`). Role scopes moved from `GET /me` to `GET /scopes` under knowledge routes.

**Open question 6 (initial design).** Holding a token for a role authorizes acting as that role without additional scopes (protocol roles double as gate roles). Operators were initially listed in `runtime` config so the runtime had no gate dependency (later replaced by scoped operator permissions; see 2026-12-04 below).

**Verification.** 340 tests total (~23 s); pyright clean. 14 new tests (ACT-1–5, TURN-1–7, ID-8–9). Of 48 mutation checks, 44 failed immediately and 4 received new assertions/tests. Manual run against uvicorn with `examples/returns-desk/person.yml`: approval returned 201, duplicate returned 200, conflicting rejection returned 409, and function actors drove the return to support's next turn.

**Lines.** ~+700/-70 source, ~+570 tests, +49 example.

**Not yet built:** browser UI (requires cookie sessions), scopes on runtime routes, and state-store pagination for `GET /turns`.

**CLI and control-plane direction.** Standardized CLI commands on `Typer` to align with modern Pydantic-based Python tooling. Longer-term direction: introduce an extensible `tb` operational CLI (e.g., `tb serve`, `tb auth login` with stored tokens) talking to the REST surface as a control plane, implemented atop a standalone client SDK. CLI commands were migrated to Typer next; `tb` remains unbuilt.

## The commands on Typer (2026-12-03)

Migrated all six executable packages (`log`, `kernel`, `identity`, `service`, `runtime`, `rest`) to Typer apps in `__main__.py`. Preserved `main(arguments) -> int` entry points and all existing commands, arguments, and options so existing CLI tests continued passing.

**Caller-visible changes.** Help output and usage errors (exit code 2) now come from Typer; business-logic refusals remain a single stderr line with exit code 1.

**Safeguards.** Set `pretty_exceptions_show_locals=False` on every Typer app so unhandled tracebacks never leak keys or secrets. Restricted Typer imports strictly to `__main__.py` so library packages keep their minimal dependency sets (enforced by `tests/test_components.py`).

**Implementation note.** Typer 0.29 bundles its own Click exception types, so `main` lets Typer exit naturally and captures the exit code.

**Verification.** 341 tests total (~26 s); pyright clean. Added one import-boundary test. Measured CLI startup at 0.08 s.

**Dependencies added.** `typer` (MIT), bringing `rich` (MIT) and `shellingham` (ISC).

**Future direction (not yet built).** Build a standalone client SDK (`tinderbox.sdk`, structured as an independently installable component under the `tinderbox` namespace) wrapping the HTTP surface, then build an extensible `tb` control-plane CLI (`tb serve`, `tb auth login`, etc.) on top of the SDK. Current CLIs operate offline on local files; `tb` will talk to running servers.

## The bridge, shaped (2026-12-03)

**Design.** The bridge follows the host log and projects each configured message into knowledge-base facts. Only message-bound parameter values are projected (never constants), ensuring idempotency under out-of-order or duplicate writes. Writes go through the gate under the bridge's own role. The bridge stores its log offset as an opaque mark inside the knowledge store atomically with each batch.

**Key design decisions:**

| Question | Decision |
|---|---|
| Where projection rules are declared | In the deployment file keyed by protocol and message (not in the protocol charter, keeping charter untouched), backed by an overridable method for code projections. |
| Handling entries that fail to apply | Quarantine the entry (with its offset and error) alongside the cursor mark, continue processing the stream, and retry quarantined entries on startup or operator request. |

**Consistency ADR.** Documented the eventual-consistency model explicitly in [ADR 0001](contributing/decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md): agents may be dispatched before the bridge finishes projecting the triggering entry, and the ADR outlines how to strengthen consistency later if needed.

## The bridge, built (2026-12-03)

Completed step 6 of the order of work and the final component of the initial architecture.

**What was built.** `tinderbox.bridge` (third surface): `Facts` (maps protocol messages to entity/link projections using message parameters); `Bridge` (follows the log, writes facts atomically with a knowledge-store mark, quarantines rejected entries for retry on startup or `retry()`, and supports `rewind(offset)`); and the `bridge` plugin writing through the gate under a dedicated role. Extended `tinderbox.knowledge` with named opaque `marks` persisted atomically with batches and a `Merge` upsert operation; added `marks` as a reserved noun in `tinderbox.service` excluded from `*` wildcards. Updated the returns-desk deployment with a bridge projecting `Return` entities linked to orders. Rules live in [bridge.md](bridge.md).

**Deviations from the shape.** Three refinements during implementation: (1) stopping drains the log to its current end so short-lived deployments do not leave trailing messages unprojected; (2) added `Merge` upsert so the bridge avoids read-before-write queries; (3) placed log reading and batch application under a single lock so `rewind` cannot interleave, eliminating an earlier guard.

**Verification.** 357 tests total (~28 s); pyright clean. 16 new tests (FACT-1–2, BRIDGE-1–10, STORE-10, KB-10–11, VIEW-9). Of 51 mutation checks, 40 failed immediately, 3 hit timeouts (waits now bounded), 7 received new assertions/tests, and 1 exposed the redundant guard removed during refactoring. Manual run of the returns-desk deployment completed 4 returns (40 entries, mark at 40, zero quarantined entries, all `Return` entities populated).

**Lines.** +564 new (`tinderbox.bridge`), ~+110 (`knowledge` and `service`), +722 new and ~+110 updated tests, +179 `bridge.md`, +31 ADR 0001, ~+60 other docs.

**Not yet built:** HTTP routes/CLI for quarantined entries and rewind, ADR 0001's consistency strengthening, and projecting messages received from remote hosts.

## Operator routes for log consumers (2026-12-03)

Exposed the bridge's `position()`, `retry()`, and `rewind()` operations over HTTP.

**Architectural boundary.** `tinderbox.rest` and `tinderbox.bridge` are both surfaces, and surfaces cannot import each other (`tests/test_components.py`). To preserve the layer rule, defined a `Consumer` port in `tinderbox.runtime` (matching Kafka's terminology for a reader managing its own offset) that the bridge attaches to and the REST surface queries.

**What was built.** In `tinderbox.runtime`: `Consumer` port (`position`, `retry`, `rewind`), `Runtime.attach(name, consumer)`, and operator methods `Operating.consumers()`, `retry(name)`, and `rewind(name, offset)`. In `tinderbox.rest` (under `runtime-routes`): `GET /consumers`, `POST /consumers/{name}/retry`, and `POST /consumers/{name}/rewind`. The `bridge` plugin attaches its `Bridge` under its entry ID without changing `Bridge` itself. Rules CONSUMER-1–4 live in [runtime.md](runtime.md), "The consumers of the log".

**Deviations from the shape.** Duplicate consumer names raise `DuplicateConsumerError` (parallel to `DuplicateActorError`, rather than `SameName` which belongs to protocols); consumer routes live in their own module `rest/consumers.py` with their own OpenAPI tag; rewind bodies require an explicit offset; and the route delegates offset validation to the consumer.

**Verification.** 361 tests total (~30 s); pyright clean. 4 new tests (CONSUMER-1–4) plus assertions added to BRIDGE-9, TURN-5, and TURN-6. All 26 mutation checks failed immediately.

**Lines.** +265/-9 source (107 port/types, 78 routes), +307/-4 tests, ~+70/-7 docs.

**Not yet built:** offline consumer CLI, ADR 0001's consistency strengthening (which would hook into `Consumer`), `tinderbox.sdk`, and `tb`.

## The log as an SSE event stream (2026-12-03)

Applications such as `knap` (`~/Projects/agents/knap`) rely on treating the protocol plane as an event source over SSE.

**Design.** Implemented as an HTTP plugin without registering a durable `Consumer`: `knap`'s UI consumer only existed to start "from now", whereas Tinderbox log reads already take explicit offsets (`Consumer` remains for durable projections like `knap`'s board model). Operators see all entries while roles see only their own; the stream reads directly from the log without waiting for projections; `from` accepts any offset, `earliest`, or `latest` (avoiding the at-most-once pitfall of `latest`-only); and a single background reader shares the end-of-log wait across many independent SSE clients.

**What was built.** In `tinderbox.runtime`: `Feed` (`start`, `after`, `follow`, `run`, `stop`, `wake`), `Runtime.watching(role)`, and `shows(entry)` on `Operating` and `Acting`. In `tinderbox.rest`: `GET /events` using FastAPI's built-in SSE support (no new dependency), plugin `event-routes`, and `RestApp.closing` so the web server closes active streams cleanly before shutdown. Rules EVENT-1–7 live in [runtime.md](runtime.md), "The log as a stream".

**Deviations from the shape.** `Feed` is constructed on `Runtime` rather than the raw log so the app shares one instance; `Feed.wake` is public for deterministic tests; the feed task stops via cancellation on shutdown, terminating active streams; role visibility checks role and protocol message rather than entry schema (since turn entries carry no message).

**Bug caught during implementation.** Readers starting before the feed task started could sleep past already-written entries; the feed task now wakes readers upon startup. Noted FastAPI serializes `data:` before `id:` on the wire.

**Verification.** 368 tests total (~33 s); pyright clean. 7 new tests (EVENT-1–7), with the three HTTP tests running against a live local server. Of 46 mutation checks, 39 failed immediately, 5 received new tests, and 2 exposed dead code (removed); all 44 remaining mutations then failed. Manual run under uvicorn delivered 12 operator events and 4 `support` events for one return.

**Lines.** ~+333/-8 source (155 feed, 73 route), ~+504 tests, ~+95 docs.

**Not yet built:** consumer-gated event delivery, browser sessions, event-kind filters, paginated log reads, `tinderbox.sdk`, and `tb`.

## Browser sessions, CORS, and Kindling begun (2026-12-03)

**Plugin vs. BFF boundary.** For a browser-facing application like `knap`, the boundary between in-process plugins and an external BFF sits at authentication: trusted in-process components run as plugins without tokens, while external clients hold per-role tokens. Eliminating most of the BFF means browsers talk directly to the REST surface, motivating CORS and session-cookie plugins.

**What was built in Tinderbox.** In `tinderbox.rest`: `browser.py` (`Sessions`, `Origins`, `CrossSite`), two routes in `session.py`, plugins `session` and `cors`, `RestApp.wrap` for middleware, and unified `deps.Bearer` reading either an `Authorization` header or (when sessions are enabled) the session cookie. CORS uses Starlette's middleware. Rules SESSION-1–4 and CORS-1–2 live in [server.md](server.md), "For a page in a browser".

**Deviation from the sketch.** Initially proposed accepting cookies on reads only, which breaks after a page reload (the browser still holds the cookie but no in-memory bearer token). Instead, cookies work on all routes, and cookie-authenticated writes enforce same-site origin checks via `Sec-Fetch-Site` (falling back to `Origin` vs. `Host`, rejecting requests with neither).

**Tripwire 2 note ("put a refusal in a surface").** `CrossSite` validation lives in `tinderbox.rest` because it inspects HTTP headers invisible to services, just like 401 checks for missing tokens.

**Verification.** 375 tests total (~36 s); pyright clean. 7 new tests, including a live-server SSE cookie test. Of 58 mutation checks, 57 failed immediately and 1 received a missing assertion. Manually verified in a real browser (`localhost:5188` → `localhost:8765`): login returned 200 with HttpOnly cookie and no token body, `GET /me`, cookie-authenticated write (201), cookie-authenticated `EventSource`, logout, then 401; requests from unconfigured origin `127.0.0.1:5188` were blocked.

**Lines.** +338/-13 source (134 `browser.py`, 46 `session.py`), +333/-1 tests, +84/-5 Tinderbox docs.

**Kindling (`apps/kindling/`).** Created as an independent downstream software-factory demo project depending on Tinderbox (never imported by Tinderbox) to validate the architecture in practice and surface friction points. Initialized with README, builder brief, friction-note template, and iteration-1 plan; no application code yet.

**Not yet built:** role switching within a session, cookie auth in OpenAPI docs, static file serving plugin, and MCP toolset plugin.

## Kindling iteration 1 and three fixes (2026-12-03)

Executed `apps/kindling/docs/iteration-1.md` and resolved the three immediately actionable findings.

**Iteration 1 deliverable (originally in `apps/kindling/`, since hoisted to [richardhundt/kindling](https://github.com/richardhundt/kindling)).** Implemented the `Work` protocol (assign, up to three patch/review rounds, outcome), a function worker, a deployment using only built-in Tinderbox plugins (zero custom plugins required), and a Lit + Web Awesome UI using session cookies. Completed without blockers and filed six friction notes ([kindling/docs/friction/](https://github.com/richardhundt/kindling/tree/main/docs/friction)).

**Verification.** Re-ran Kindling's 6 tests and pyright (all passing), verified zero edits outside `apps/kindling/`, confirmed the four required frontend packages, and walked the full workflow manually in the browser (creating project/task, assigning, receiving patch via live SSE without reload, requesting revision, approving second patch, and inspecting operator view). Not manually tested: concurrent users and task dependency blocking in the UI.

**Triage of the six friction notes:**

| Note | Classification | Resolution |
|---|---|---|
| 001: no CLI to compile a charter to a protocol document | Missing command | Built `python -m tinderbox.runtime compile` (RUNTIME-11) |
| 002: filled-template payload shape undocumented | Doc gap | Added example in [runtime.md](runtime.md), "Over HTTP" |
| 006: quoted values in `in.(...)` lists matched nothing | Bug in ported parser | Fixed with FIND-9 in [knowledge.md](knowledge.md) |
| 004: engine allows assigning a blocked task | By design (principle 6 — application rule) | No Tinderbox change |
| 005: CLI cannot specify a custom principal key | Missing convenience feature | Open (deferred) |
| 003: role SSE stream omits other roles' messages | Design choice (how UI learns of KB updates) | Open (deferred) |

**Changes implemented.** Added `document_of(charter, name=None, budget=3000)` (with `NoSuchProtocol` and `NotShownSafe`) and the `compile` CLI command in `tinderbox.runtime`, reproducing `refund.protocol.json` byte-for-byte. Added `parse_quoted` to the query parser for `in` lists and groups. Configured `testpaths` in root `pyproject.toml` so Tinderbox's suite excludes `apps/`.

**Proposed charter cleanup (not made there).** `charter.verifier.verdict.verdict` returns a plain `dict` while `ProtocolDocument.with_verdict` expects a `Verdict`, forcing callers to cast.

**Verification.** 377 Tinderbox tests (~36 s) + 6 Kindling tests; pyright clean. 2 new tests (FIND-9, RUNTIME-11). All 24 mutation checks failed; removed two unreachable code paths beforehand.

**Lines.** +128/-13 source, +80/-1 tests, +29/-1 docs (excluding this section).

## Scoped operator permissions and namespaced nouns (2026-12-04)

A single role can both participate in protocols and hold operator permissions, but roles listed under `operators:` on `runtime` previously had unrestricted operator access. Replaced that binary list with scoped gate permissions using dotted namespace prefixes so subsystem nouns stay cleanly separated from ontology entity types.

**What was built.**

- **Gate (`tinderbox.gate`):** dotted nouns (`runtime.parked`, `gate.grants`) belong to owning subsystems and are excluded from wildcard `*` (`Scope.allows`). Centralized `Refused` and `Scopes.need` here; added `own()` for subsystems to register their nouns, `held(role)` to inspect grants, and standalone CLI `python -m tinderbox.gate` for deployments without a knowledge server. Rules SCOPE-4 and GATE-8–10 in [gate.md](gate.md).
- **Knowledge service:** renamed its four admin nouns to `knowledge.ontology`, `knowledge.marks`, `gate.grants`, and `identity.principals`, removing the reserved-word list so ontology entity types can use any name.
- **Runtime:** `Operating(runtime, scopes)` checks scopes on `runtime.log`, `runtime.parked`, and `runtime.consumers` via `runtime.operating(scopes)` and `runtime.watching(role, scopes)`. Removed `operators` config and `NotAnOperator`. Runtime depends only on `Scopes`, not `Gate`.
- **REST surface:** `RestApp(identity, gate)` requires a `Gate` alongside `Identity` (`Held` dependency). The `rest` plugin registers runtime nouns on the gate; `knowledge-server` provides its gate, or standalone plugin `gate` provides one from a directory.

**Design choices.**

| Choice | Rationale |
|---|---|
| `RestApp` always requires a `Gate` | Provides a single scope-resolution dependency for runtime and plugin routes; deployments without a knowledge server add the `gate` plugin. |
| Nouns for unregistered owners are not rejected offline | Offline CLI commands do not know about runtime; live deployments register nouns so HTTP grants validate and `stale()` detects mistakes. |
| No namespace wildcards (`runtime.*:read`) | Not needed; explicit nouns produce clearer refusal messages. |
| Hard rename of the four admin nouns | No backward-compatibility shims; existing grants must be recreated. |

**Reversed choice (2026-12-03).** Reverses configuring `operators` on the `runtime` entry (originally done to avoid coupling runtime to the knowledge server's gate). The two services remain decoupled: the REST surface queries the gate and passes `Scopes` to the runtime.

**Principle 7 note.** Operating is now a fourth access question answered by the gate; `runtime.log:read` grants cross-role visibility beyond a protocol role's own record (explicitly scoped rather than hidden in an `operators` list).

**Verification.** 382 Tinderbox tests (~35 s) + 6 Kindling tests; pyright clean. Added SCOPE-4, GATE-8–10, and updated ACT-4, TURN-4, CONSUMER-2–4, EVENT-3. Of 36 mutation checks, 35 failed immediately and 1 revealed a redundant sort (removed).

**Lines (approximate).** ~+450/-165 source (101 gate CLI), ~+300/-105 tests (estimated alongside uncommitted session/CORS edits; prior estimate was 300 source lines).

**Not yet built:** prefix wildcards, OpenAPI cookie/scope annotations, and moving role-submit auth out of the host.

## Kindling iteration 2 and seven fixes (2026-12-04)

Executed `apps/kindling/docs/iteration-2.md`: UI users keep protocol roles plus `runtime.log:read`; an LLM worker with knowledge tools overlays the function worker via a named patch; project structure, components, and doc sections populate the knowledge base with Tinderbox as the first project. Iteration 2 completed without blockers and filed nine friction notes (007–015). Manual browser verification against a live model completed two passes of one task across 18 model requests with live UI updates and no page reloads.

Resolved the seven non-decision notes:

| Note | Issue | Fix in Tinderbox |
|---|---|---|
| 008 | `docs/contributing/architecture/primitives.yaml` was invalid YAML (unquoted multi-line `summary` values containing colons) | Switched `summary` fields to folded blocks (`>-`) and added `tests/test_primitives.py` to validate YAML, groups, and paths. |
| 013 | `docs/runtime.md` "Known limits" still claimed sessions were unbuilt | Updated both limits; clarified scope limit applies to a role's own turns. |
| 007 | Patching an entry to a different plugin keeps existing config keys without documentation | Documented under "Patches" and "Known limits" in `docs/kernel.md` and enforced in CONFIG-2's test (behaviour unchanged). |
| 010 | Only model API keys read from environment variables | Documented under "The model of an entry" in `docs/runtime.md` to put machine-specific URLs in named patches; no `url_env`. |
| 011 | Single-message turns produce a different decision schema than documented | Added clarifying sentence in `docs/actors.md`. |
| 014 | Knowledge-tool arguments were undocumented outside source code | Documented arguments, `incoming` direction, and return shapes in `docs/tools.md`. |
| 015 | `POST /batch` operation payloads were undocumented | Added example and per-operation fields in `docs/server.md`. |

**Two open notes deferred:** 009 (entity IDs containing `/` fail `GET /entities/{type}/{id}` — either accept `{id:path}` or document querying via list) and 012/003 (single-enactment UI reads the whole log from offset 0 because SSE has no filter and `GET /record` only returns one role's record).

**Verification.** 25 tests (`tests/kernel`, `tests/test_primitives.py`, `tests/test_components.py`); pyright clean; verified batch doc example against Pydantic models. Zero source lines changed; +8 lines in CONFIG-2 test and +47 lines in `test_primitives.py`.

## Entity IDs as path parameters (2026-12-04)

Addressed Kindling friction note 009 (entity IDs containing `/` failed `GET /entities/{type}/{id}` even when URL-encoded).

- **Root cause.** Standard HTTP servers (not just FastAPI) decode `%2F` back to `/` before routing, so single-segment `{id}` never matches.
- **Why generated IDs were rejected.** Protocol keys serve as natural IDs for idempotent bridge upserts (`Merge`) and re-imports; generated IDs would force every external writer to perform a lookup before writing.
- **Why IDs stay unrestricted.** Protocol keys can be arbitrary strings used directly by the bridge; banning `/` would quarantine valid protocol projections.
- **Decision.** Updated all four entity routes to `/entities/{type}/{id:path}`, enforced by REST-13.

| Design choice | Rationale and trade-off |
|---|---|
| No special-case rejection of empty IDs | Avoids adding an extra rule; trade-off is that `/entities/Order/` resolves to entity ID `""` rather than redirecting to the list, and `PUT` creates it. |
| Document edge-case proxy limits rather than disallowing them | Clients normalize `.` and `..`, and reverse proxies may collapse `//` or reject `%2F`; affected entities remain accessible via list and batch endpoints (`docs/server.md`, "Known limits"). |
| Principal names unchanged | Appear mid-path in three routes; no principal with `/` has been needed yet. |

**Verification.** 64 tests (REST, service, bridge) + 12 Kindling tests. Reverting each of the four routes back to `{id}` failed REST-13. +5 source lines modified, +21 test lines added.

## Trajectories: per-turn agent telemetry beside the log (2026-12-04)

Following Kindling notes 012 and 003, task history has two distinct halves—the protocol record and the detailed execution trajectory (tool calls, intermediate outputs, and model exchanges, analogous to `knap`'s AG-UI trajectories)—and Tinderbox was not yet capturing the latter.

- **Storage boundary.** Trajectories live beside the log in a plugin keyed by turn rather than inside the log, treating them as telemetry/logging rather than event sourcing. Recorded in [ADR 0002](contributing/decisions/0002-a-trajectory-is-not-in-the-log.md) alongside the trade-off that this store cannot be rebuilt from the log.
- **Retention.** Configurable retention setting, defaulting to indefinite retention so trajectories can serve as episodic memory unless pruned.

**What was built ([trajectory.md](trajectory.md)).** New component `tinderbox.trajectory`: turn identifiers, per-dispatch runs, and a SQLite store of AG-UI events. `AgentActor` notifies an observer on every model request, response, and tool call (AGENT-15); `Runtime.observe` broadcasts dispatch outcomes; `Recorder` persists runs tagged with `cause`, `attempt`, and resulting log `offset` for exact correlation with the log. Added plugins `trajectory` and `trajectory-routes` behind scope `trajectory.events:read`. Rules TRAJ-1–13.

| Design choice | Rationale and trade-off |
|---|---|
| Iterate Pydantic AI runs step-by-step instead of subscribing to its event stream | Subscribing forces Pydantic AI to request streaming completions, which broke the test `FunctionModel`. Trade-off: no token-by-token streaming, and Pydantic AI's built-in AG-UI adapter is bypassed. |
| `Runtime.observe` instead of a separate `Observers` port | Observers see all roles, fitting directly on `Runtime` beside `tell` and `attach`. |
| AG-UI event format (`ag-ui-protocol`, MIT) | Matches the format `knap`'s frontend already consumed. |
| Store full tool outputs unless `longest` is configured | Supports episodic memory by default (manual test recorded a 34,000-char search result). |

**Not yet built:** Kindling UI integration, trajectories for decision/function actors, and agents querying their own past trajectories.

**Verification.** 400 Tinderbox tests (~39 s); pyright clean. Of 50 mutation checks, 47 failed immediately, 2 exposed missing assertions (now added), and 1 was unobservable. Manual run with Kindling's agent recorded 116 events over 135 s, closing with the exact offset of `Patch1`.

**Lines.** ~+1,100/-8 source (900 across 7 new files), ~+650 tests.

## Plugin freedom vs. Tinderbox's own discipline (2026-12-04)

Surveying Cordis's signaling primitives (broadcast events, bail events, `next()` middleware waterfalls, service replacement, and scopes) highlighted that Tinderbox's kernel lacked them: services were registered strictly by type (`Clash` on duplicates), individual services exposed custom registration methods (`Runtime.tell`, `attach`, `observe`, `Toolsets.offer`, `RestApp.include`, `Gate.own`), and nothing swapped at runtime.

Rather than restricting kernel capabilities out of concern that middleware could alter protocol dispatch behaviour, the architecture separates kernel flexibility from Tinderbox's own discipline: the kernel exposes general interception mechanisms for downstream applications that need them (leaving operators accountable for plugins they install), while Tinderbox's own components abstain from interception. Added principle 13 ("the kernel offers; Tinderbox's own components abstain"), scoped tripwires 2 and 3 specifically to Tinderbox's own code, and added tripwire 9 (checking whether any Tinderbox component relies on interception to work). Passive listening (bridge, trajectory recorder) is not interception; Tinderbox's only remaining tripwire-2 exception is the `session` plugin's cross-site cookie check.

## Kernel events and consolidated signaling (2026-12-04)

Audited Cordis 4.0.5 directly and consolidated Tinderbox's notification signaling onto the kernel event bus.

**Findings from Cordis 4.0.5 source (MIT, inspected for design reference only).** Plugins register via `ctx.on` (auto-removed on unload) and emitters choose from five dispatch modes (`emit`, `parallel`, `serial`, `bail`, `waterfall`). Contrary to an initial assumption, `reflect.ts` rejects duplicate providers in the same scope ("has been registered at"): services are overridden via isolated scopes (`ctx.isolate`), dynamic provider swaps (reloading consumers), or intercepting lookups via the `internal/get` waterfall.

**Boundary between events and service registries.** `tell` and `observe` were notification signals suited to the event bus, whereas `attach` and `offer` are service-owned registries (like `include` and `fill`), which Cordis likewise keeps on services. Those registries stay.

**What was built ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Events"; KERNEL-10–15).** `tinderbox.kernel.Events` supporting all five dispatch modes; plugins subscribe with `ctx.on(EventClass, listener)` (reverted on unmount) and fire via `ctx.events`. Events are typed class instances owned by their defining subsystem.

| Previously | Now |
|---|---|
| `Runtime.tell` | `TurnParked` |
| `Runtime.observe` and `Observer` | `AgentEvent`, `AskEnded` (subscribed to by the trajectory recorder) |
| `RestApp.closing`, `RestApp.close` | `AppClosing` |
| None | `Asking`: waterfall wrapping each actor dispatch; Tinderbox registers no listener (principle 13, tripwire 9). RUNTIME-12. |

| Design choice | Rationale and trade-off |
|---|---|
| Class-keyed events instead of string names | Matches service typing; enables static checking and discoverability in the owner's module. |
| `emit` and `bail` reject coroutine functions | Cordis ignores returned promises, whereas in Python an unawaited coroutine never executes. |
| `next()` accepts a replacement event object | Events are immutable rather than mutated in place as in Cordis. |
| Single waterfall (`Asking`), none yet around tools or model requests | Covers dispatch first; Pydantic AI's tool/request hooks added next. |
| No scopes, dynamic services, or kernel lifecycle events yet | Kernel still mounted statically at startup (choice of 2026-12-02) with no plugin tree. |
| Uncaught exceptions from `TurnParked` listeners abort the run (as an exception group) | Matches previous `tell` behaviour so broken escalation paths fail loudly. |

**Verification.** 408 Tinderbox tests + 12 Kindling tests; pyright clean. Of 31 mutation checks, 28 failed immediately and 3 exposed missing assertions (now added).

## Model-request and tool-call waterfalls (2026-12-04)

Extended kernel waterfalls to wrap individual model requests and tool calls.

**What was built.** Added `ModelRequesting` and `ToolCalling` waterfalls on the runtime (RUNTIME-13, ROLE-11). Implemented via a Pydantic AI capability (`FiresEvents`) passed by the `agent` plugin (`AgentActor` accepts `capabilities=` so deployments can supply additional Pydantic AI capabilities too). Listeners inspect the turn plus the model request or tool name/arguments, and may proceed, pass modified arguments, or short-circuit with a custom result. Tinderbox registers no listeners of its own.

**Trajectory recorder unchanged.** `AgentActor` already emits model requests, responses, and tool results before the next request, so wrapping tool calls would not improve UI timing—and wrapping via waterfalls would violate principle 13. The recorder stays a passive listener.

**Manual test.** Ran Kindling's agent with a custom timing plugin around both waterfalls: 9 tool calls and 11 model requests over 177 s. Exposed latency growth directly (1.4 s on message 1 vs. 56 s on message 21 after four ~30,000-char search results), immediately illustrating truncation as a prime use case for tool waterfalls.

**Verification.** 410 Tinderbox tests; pyright clean; all 7 mutation checks failed immediately.

## Typed event classes (2026-12-04)

Addressed two gaps in the event system: lack of startup visibility into registered listeners, and mismatched listener signatures failing only at emit time. While developers remain responsible for the plugins they install, emitting one informative startup log line per listener aids debugging, and typing event base classes enforces listener signatures statically and at registration time.

**What was built ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), KERNEL-16).** Events subclass `Told`, `Asked[R]` (initially `Question[R]`), or `Around[R]`, fixing both their dispatch mode and listener signature (`(event)` vs. `(event, next)`). Both pyright and runtime `on()` / dispatch checks reject mismatches. Startup logs report `listens to`, `answers`, or `is around`.

| Design choice | Rationale and trade-off |
|---|---|
| One dispatch mode per event class | Unlike Cordis (where callers pick per emit), fixing the mode on the class makes listener signatures statically checkable. |
| Named `Asked` (renamed from `Question` the same day) | Aligns event naming with `Told` (using past-participle event names rather than a noun). Coexists cleanly in separate modules with `tinderbox.host.Asked`. |
| Listener return types not runtime-checked against `R` | Python's typing cannot enforce it without extra machinery; emit return types remain typed by `R`. |
| Builtins whose signatures `inspect` cannot read are accepted | Avoids false rejections on C builtins. |

**Verification.** 411 tests; pyright clean. Of 12 mutation checks, 11 failed immediately and 1 corrected a test fixture.

## Target audience and plugin groups in the kernel (2026-12-04)

**Target audience and mechanism vs. policy.** Omitting built-in multi-tenancy keeps Tinderbox's core components simple, but should not prevent downstream deployments from building multi-tenancy via plugins. Tinderbox targets teams assembling bespoke agentic business-process systems (e.g., e-commerce, finance, or insurance) from composable Cordis-style building blocks with minimal engineering overhead. Kindling validates this experience, but is not the only target use case.

Kernel features are therefore judged by whether downstream deployments can build capabilities without modifying Tinderbox, not solely by whether Tinderbox itself uses them. Updated principles 9 and 10 to "no tenants of Tinderbox's own" and "lite components, a general kernel".

**What was built ([kernel.md](https://github.com/richardhundt/firebox/blob/main/docs/kernel.md), "Groups"; KERNEL-17–21, ROLE-12).** Plugins mount child plugin trees via `ctx.group(plugins)`, with `Kernel` as the root group. Services resolve in the current group or ancestors (with logged shadowing), sibling groups stay isolated, and events travel both up and down the tree. Added the `group` plugin mounting inline or included YAML entry lists.

| Design choice | Rationale and trade-off |
|---|---|
| Named "group" rather than "scope" | Avoids colliding with gate scopes (`Task:read`) and matches Cordis terminology. |
| Groups isolate all provided services automatically | Unlike Cordis's opt-in per-key isolation, prevented accidental tenant leakage if a key was forgotten; shared services had to be provided above sibling groups (later superseded by per-service realm isolation). |
| `Plugin.needed(root)` for config-derived dependencies | Lets the static kernel resolve mount order when a group's needs depend on its configured entries. |
| Startup groups share the root `ready` and task-start phase | Ensures group plugins see top-level registrations; dynamically mounted groups start independently. |
| Group events attach to the parent bus at mount time | Keeps `plan` purely side-effect-free when constructing groups for inspection. |

**Not yet built:** mounting a group's `RestApp` under a URL prefix (with the mounting side choosing the prefix so plugins stay unaware of mount paths), config write-back, or mounting groups over HTTP.

**Verification.** 417 tests; pyright clean; all 30 mutation checks failed immediately.

## Path-mounted sub-applications (2026-12-04)

Groups allowed running separate tenant protocols, but two tenants still could not share one HTTP server because both needed `/turns`. Having the mounting side decide the URL prefix keeps plugins unaware of where they are mounted and avoids namespace reservations.

**What was built ([server.md](server.md), MOUNT-1–5).** `RestApp.mount(path, app)` and the `mount` plugin (a `group` with a `path`). Each mounted group owns its own `rest`, `identity`, and `gate` plugins, while the enclosing `mount` entry specifies its URL prefix. Session cookies scope their `Path` attribute to the mounted app's prefix.

| Design choice | Rationale and trade-off |
|---|---|
| Mount each group's full app including its own sign-in | Keeps tenant principals and tokens strictly separate; trade-off is that the top-level app still needs an identity and gate. |
| Scope session cookies to the mounted path | Prevents two mounted desks on the same host from overwriting each other's cookies. |
| Added `Group.own(service)` | Ensures `mount` only mounts the child group's own `RestApp`, never accidentally re-mounting the parent's app. |
| Allow mounting sub-apps after the parent app is built | Supports plugins that add tenants dynamically at runtime. |

**Correction discovered via mutation testing.** Child SSE streams do not rely on receiving the top-level web server's `AppClosing` event to close: child group tasks stop before parent group tasks, so the child feed already terminates before the server closes.

**Verification.** 422 tests; pyright clean. Of 17 mutation checks, 15 failed immediately, 1 exposed a missing test case, and 1 revealed the unobservable shutdown path above.

## Extracting the kernel as `firebox` (2026-12-04)

Because the plugin kernel is general-purpose beyond Tinderbox, hoisted it into its own top-level package named `firebox` (the chamber where the fuel burns, pairing with `tinderbox`).

**What moved.** Relocated `src/tinderbox/kernel/` → `firebox/src/firebox/`, `tests/kernel/` → `firebox/tests/`, and `docs/kernel.md` → `firebox/docs/kernel.md` with its own `pyproject.toml`. Tinderbox now depends on `firebox`, imports `firebox`, runs `python -m firebox`, and registers plugins under the `firebox.plugins` entry-point group. Removed `tinderbox.kernel` completely. **Earlier sections above keep the historical name `tinderbox.kernel`.**

| Design choice | Rationale and trade-off |
|---|---|
| Subdirectory project inside this repository initially | Co-located while both evolve rapidly; easy to extract into its own repository later. |
| Single `firebox.plugins` entry-point group | Plugin authors target one group; trade-off is shared short-name namespace across apps in the same venv. |
| Unchanged deployment filenames | Loader derives patch filenames from the root filename, so Tinderbox keeps `tinderbox.yml` while firebox examples use `firebox.yml`. |
| Preserved rule IDs (KERNEL-1–21, CONFIG-1–7) | Keeps existing cross-references valid; firebox's doc temporarily still mentions Tinderbox plugins (noted at its top). |
| Firebox is external; components never import it | `tests/test_components.py` restricts firebox imports to services/surfaces; firebox tests assert zero Tinderbox imports. |

**Remaining work:** PyPI publishing (installed via `--no-deps` until published) and splitting Tinderbox-specific docs out of `firebox/docs/kernel.md`.

## Preparing firebox for public release (2026-12-04)

Prepared `firebox` for standalone open-source release on GitHub and PyPI under the Apache-2.0 license.

**Documentation split.** Rewrote `firebox/docs/kernel.md` as a standalone reference with zero Tinderbox references (preserving KERNEL-1–21 and CONFIG-1–7 verbatim). Extracted Tinderbox's plugin inventory, knowledge-server plugins (PLUGIN-1–4), events, and notes into [plugins.md](plugins.md).

**Release packaging.** Added README, Apache-2.0 license, changelog, runnable `examples/greeter`, GitHub Actions CI (tests, pyright, example on Python 3.13 and 3.14), and OIDC trusted-publishing release workflow for PyPI. Set version `0.1.0` and updated one test to resolve firebox's own `group` plugin instead of Tinderbox short names so firebox's suite passes standalone.

| Design choice | Rationale and trade-off |
|---|---|
| Standard pyright mode (matching all three projects) | Strict mode flagged 30 test-only annotations without catching behavioural bugs. |
| Absolute URLs in README | PyPI does not resolve relative links (URLs resolve once the GitHub repo exists). |
| Release workflow validates tag matches `v<version>` | Prevents mismatched tags from publishing under the wrong version. |

## Firebox published; Tinderbox depends on the package (2026-12-04)

Created public repository `richardhundt/firebox` from a single clean commit (excluding Tinderbox history), configured PyPI trusted publishing, tagged `v0.1.0`, and published via GitHub Actions. Updated Tinderbox to require `firebox>=0.1` and deleted the local `firebox/` directory.

| Artifact | New location |
|---|---|
| Kernel source, tests, example, and docs | `github.com/richardhundt/firebox` (local sibling checkout `../firebox`) |
| Published package | PyPI `firebox` (`pip install -e '.[test]'` installs it) |
| Tinderbox plugin docs | [plugins.md](plugins.md) |
| Architecture map entry | Tinderbox's five plugin modules and `docs/plugins.md` |

**Co-development workflow:** overlay the sibling checkout with `_venv/bin/pip install -e ../firebox --no-deps`. **Earlier sections above refer to the former `firebox/` subdirectory; their links now point to the public repo.**

**Trade-off:** cross-cutting changes require commits in two repositories and a firebox release before Tinderbox can depend on them; firebox's test suite now runs in its own CI.

## Firebox 0.2.0 and 0.3.0 (2026-12-05)

To close the lifecycle gap with Cordis—where plugins can wait for services rather than failing when a dependency is absent—firebox 0.2.0 (2026-12-04) and 0.3.0 (2026-12-05) implemented the reactive lifecycle ([firebox-reactive-lifecycle.md](firebox-reactive-lifecycle.md) documents the scope and Cordis paper notes; full change list in firebox's changelog).

| Version | Key additions |
|---|---|
| 0.2.0 | Live plugin `add`, `remove`, and `replace`; plugins wait for missing services; dependents automatically remount when providers change. |
| 0.3.0 | Per-consumer service factories; kernel lifecycle and failure events; `supervisor` plugin; `apply` config reconciliation; `SIGHUP` deployment reload. |

Because Cordis (and Koishi, the framework behind it) reflects battle-tested production experience rather than purely theoretical design, firebox treats Cordis's design as its baseline and documents every departure with explicit rationale.

**Impact on Tinderbox.** Bumped dependency to `firebox>=0.3`. No Tinderbox source files changed; two `plan` tests narrowed assertions to plugin lines. `python -m firebox run` now reloads config on `SIGHUP` instead of exiting.

**Unadopted features and bug fixed.** Tinderbox does not yet mutate plugins at runtime or include a `supervisor` entry. Manual testing of the knowledge-server example revealed that replacing a route plugin did not reach uvicorn; fixed the web server to serve the current app dynamically on each request ([plugins.md](plugins.md), PLUGIN-5 and "Known limits").

## Commutative service registration (2026-12-05)

Kindling's fourth iteration tested a broken worker function under a supervisor; the runtime failed instead of the worker, bringing down seven dependent components. Rather than patching firebox away from Cordis's lifecycle to accommodate Tinderbox's plugins, a full gap analysis against Cordis was performed ([firebox-cordis-gaps.md](firebox-cordis-gaps.md)).

The real defect was in Tinderbox's own services. Cordis section 3.4.2 requires service providers to offer commutative registrations that take effect at any time and revert cleanly on unload; three Tinderbox services had snapshotted registrations once at `ready`. Firebox's baseline rule is that behaviour should subsume the paper: any departure must be opt-in, additive, or sit at the host boundary.

| Service | Previously | Updated |
|---|---|---|
| App routes | Built once when the web server task started | Served dynamically on each request ([plugins.md](plugins.md), PLUGIN-5) |
| Runtime actors | Frozen at runtime start; late registration raised `Running` | Actors register/withdraw dynamically; newly registered actors immediately receive pending turns ([runtime.md](runtime.md), RUNTIME-6; [host.md](host.md), DISP-24) |
| Agent tools | Snapshotted once at `ready` | Read dynamically at each turn (ROLE-6) |

**Per-actor fault isolation (DISP-25, ROLE-13).** Unclassified actor errors previously aborted the entire runtime. Under the kernel, they now fail only the actor's own plugin: the runtime withdraws that actor and keeps running, re-dispatching the turn once a replacement actor registers. Because the Cordis paper models only load-time failures, request-time fault isolation is Tinderbox's own design.

**Remaining gaps:** app middleware still executes in mount order (the paper's canonical non-commutative counter-example), and SSE streams still close if the runtime itself is replaced (Kindling friction note 022).

## Firebox 0.4.0: per-plugin fiber state machines (2026-12-05)

Implemented G1 and G2 (design note in [firebox-fiber-lifecycle.md](firebox-fiber-lifecycle.md)). Firebox's lifecycle now implements Cordis Algorithm 5: each plugin transitions independently through `inactive`, `loading`, `active`, `unloading`, and `failed` in its own task, removing the kernel-wide lock.

**Impact on Tinderbox.** Startup no longer aborts when a plugin fails or lacks a provider; other plugins mount normally. Updated 15 Tinderbox tests expecting startup rejection to use `Kernel.start(strict=True)` or `check()`, and updated 9 documented rules accordingly. Deployments requiring all plugins to start pass `python -m firebox run --strict` ([plugins.md](plugins.md), "A wrong deployment"). Zero Tinderbox source files changed; Kindling's plugin and UI adopted the new state names.

## How decisions are recorded

Early design decisions were recorded inline in this founding note. On 2026-12-02, the project adopted an Architecture Decision Record (ADR) discipline under `./docs/contributing/decisions/` using a concise half-page post-decision `template.md` with explicit reopening criteria ([contributing/decisions/](contributing/decisions/index.md)). Historical entries above remain here without duplication.
