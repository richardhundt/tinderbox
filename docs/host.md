# The host

`charter`'s engine is pure: it evaluates a record and returns an outcome. The host persists those records over an append-only log. It is the second component of Tinderbox, importing only `charter` and the Python standard library; it accepts any log implementing `append` and `read` (matching its `Log` protocol) without importing `tinderbox.log`.

## Overview

```python
host = Host(log, [(protocol, "customer"), (protocol, "support")], state)   # hosted roles and read-model state store

host.opening(hash, "customer", seed=None)    # opening Turn to start an enactment, or None
host.submit("customer", transaction)         # engine decides; accepted messages append to the log
host.turns(hash, "support")                  # enabled Turn for each enactment with a record
host.receive(sent)                           # deliver a message from another host
host.record(hash, "support", keys)           # record of one enactment, or None
host.records(hash, "support")                # records of all enactments for this role

dispatcher = Dispatcher(host, log, actors)   # drive actors reactively from the log
async for result in dispatcher.run(): ...    # sequential dispatch until the end of the log
```

A host maintains **one isolated record per role per enactment**, matching `charter`'s peer model. Even when both sender and receiver are roles on the same host, a message is sent from the sender's record and delivered into the receiver's record. A role therefore behaves identically whether it shares a host or runs on its own host, and moving a role between hosts changes no protocol outcome.

The log is the source of truth: every message accepted by the engine is appended as a log entry. Beside the log, the host maintains materialized per-role enactment records in a **state store** (`StateStore`) indexed by key. The state store is derived entirely from the log and can be rebuilt from it at any time.

## The turn

```json
{"protocol": "sha256:8ad5…", "role": "support", "templates": [...], "record": {...}}
```

A `Turn` is the input handed to an actor for one enactment: the protocol hash, the role name, the message templates currently enabled for that role, and the role's record. Actors receive their role's record alongside their templates; because the record contains only messages the role sent or received (`HOST-2`), it reveals nothing the role has not already observed. See [actors.md](actors.md) for the full schema.

## Log entry formats

### Message entries (`HostEntry`)

```json
{"form": "host.entry/1",
 "kind": "sent",
 "role": "support",
 "seed": {},
 "message": {"protocol": "sha256:8ad5…", "message": "Approve", "keys": {"returnId": "R-1"},
             "in": {"item": "Trail Runner shoes, size 44", "reason": "A full size too small"},
             "out": {"decision": "approved", "label": "DHL-RET-R-1"}},
 "envelope": {}}
```

| Field | Description |
|---|---|
| `form` | Schema identifier (`"host.entry/1"`). |
| `kind` | `"sent"` if the role sent the message, or `"received"` if the role received it. |
| `role` | Local role whose record contains the message, allowing consumers to identify the role without loading the protocol. |
| `seed` | The record's seed, included in every entry so each entry is self-contained. |
| `message` | A `charter` sent message (specification section 9.9), with all values in normal form. |
| `envelope` | Caller-owned JSON object preserved verbatim by the host and never inspected by it. For local-to-local delivery within a host, the host sets `{"sent_at": n}`, where `n` is the offset of the corresponding `sent` entry. |

### Turn lifecycle entries (`Parked` / `released`)

```json
{"form": "host.turn/1", "kind": "parked",
 "protocol": "sha256:8ad5…", "role": "support", "keys": {"returnId": "R-1"},
 "cause": 1, "error": "ModelConnectionError", "why": "Connection error.", "reason": "exhausted", "attempts": 3}

{"form": "host.turn/1", "kind": "released",
 "protocol": "sha256:8ad5…", "role": "support", "keys": {"returnId": "R-1"}}
```

| Field | Description |
|---|---|
| `kind` | `"parked"` stops further dispatches of the turn until intervention; `"released"` re-enables it for dispatch. |
| `protocol`, `role`, `keys` | Identifies the turn: protocol hash, role name, and enactment entry-key values. |
| `cause` | Offset of the log entry that triggered the turn, or `null`. |
| `error`, `why` | Exception class name and message from the final failure. |
| `reason` | `"permanent"` for an immediate permanent failure, or `"exhausted"` after transient retries ran out. |
| `attempts` | Total dispatch attempts made before parking. |

`Host.park` and `Host.release` append these entries, and `Host.parked()` returns the list of currently parked turns (`list[Parked]`). A turn stays parked from its `parked` entry until either a matching `released` entry or a message entry updating that role's record in the same enactment (a record change begins a new turn). Because parked state is derived solely from the log, a restarted host restores the exact same parked turns.

Turn lifecycle entries never modify a role's protocol record.

### Protocol definition entries (`host.protocol/1`)

```json
{"form": "host.protocol/1", "kind": "defined",
 "protocol": "sha256:8ad5…",
 "body": {"name": "Refund", "roles": [...], "bindings": [...], "messages": [...]}}
```

Before appending the first accepted message for a protocol content hash, the host lazily writes one `host.protocol/1` entry carrying the protocol's canonical body (`Protocol.to_body()`). This makes the log self-describing for protocol upgrades: when a deployment restarts with a newly compiled version (`v2`) of the same protocol name, the host recovers any previously enacted version (`v1`) directly from the log (and caches it in the state store's `protocol` table, `SqliteState.FORM = 2`) as a **draining protocol** (`host.draining_protocols`). In-flight `v1` enactments drain cleanly alongside new `v2` enactments without needing to keep the `v1` JSON file on disk, while logs containing unrelated protocol names remain rejected (`HOST-13`).

## The state store

The log is an append-only source of truth with full retention and no compaction, expected to grow to millions of records. Holding all enactment records in memory does not scale and scanning the entire log on startup is unacceptable. Persisting the read model on disk avoids both limits without changing protocol semantics.

The log is ordered by time, whereas host queries look up records by enactment key. To support single-enactment lookups without holding all records in memory or scanning the entire log on startup, the host maintains a keyed read model beside the log:

```text
 submit / receive / park / release              turn, record, opening      reads one Row by key
        │                                       turns                      reads open Rows for a role
        ▼                                       parked                     reads Rows with a parked turn
   engine evaluates on the Row's record
        │
        ▼
   log.append(entry)             source of truth
        │
        ▼
   state.write(rows, mark)       read model: flushed once per call after log appends; safe to lose
```

**Terminology.** An *entry* (`LogEntry` / `HostEntry`) is stored in the log. A *record* is `charter`'s state for one role in one enactment. A *row* (`Row`) is a persisted record in the state store together with host metadata.

| `Row` field | Description |
|---|---|
| `protocol`, `role`, `enactment` | Composite primary key. `enactment` is the canonical JSON bytes of the enactment's normalized entry-key values. |
| `record` | Complete `charter` record for the role, replaced whole on each update. |
| `open` | Boolean indicating whether the role had at least one enabled message when the row was written. |
| `parked`, `parked_at` | `Parked` metadata and log offset of the parking entry if currently parked, else `None`. |

| `Mark` field | Description |
|---|---|
| `offset` | Next log offset not yet folded into the state store. |
| `digest` | SHA-256 hex digest of the entry at `offset - 1` (or `None` at offset 0), used to verify the state belongs to this log. |
| `roles` | Canonical JSON of the host's `(protocol_hash, role)` pairs. |
| `delivered` | Offset below which all local-to-local sends have been offered to their local receiver. Equals `offset` except when a process crashed between a send and its delivery or mid-startup. |

The storage port is `StateStore`, defining `mark`, `get`, `rows`, `open_rows`, `parked`, `protocols`, `has_rows`, `write`, and `close`. Two implementations ship with Tinderbox:

| Implementation | Storage | Startup behavior |
|---|---|---|
| `MemoryState` | In-process memory (default when `state=None`) | Replays the entire log from offset 0 |
| `SqliteState` | Single SQLite file (`SqliteState.create`, `SqliteState.open`) | Replays only entries appended since the stored `Mark` |

**Startup replay.** The host reads the single entry before `mark.offset` to verify the digest, folds every entry from `mark.offset` onward into its role record, and then offers every `sent` entry from `mark.delivered` onward to its local receiver (already-delivered messages return `"duplicate"` and write nothing). State updates flush every 500 entries (`BATCH = 500`) during catch-up so rebuilding from a long log uses bounded memory.

**Crash recovery.** Because the host flushes state once per call after its log appends, crashing at any point recovers to the same state as an uninterrupted run:

| Crash point | Log contents | Behavior on next startup |
|---|---|---|
| Before `sent` append | Nothing | No effect |
| After `sent`, before local `received` | `sent` | Folds `sent` into sender's record and delivers to local receiver |
| After both appends, before `state.write` | `sent` and `received` | Folds both; re-offering `sent` to receiver returns `"duplicate"` |
| After `state.write` | `sent` and `received` | Nothing to replay |

`tests/host/test_host_state.py` injects crashes before every log append and every state write and verifies identical resulting rows.

**State validation (`StateMismatchError`).** If a state store does not match the host—removed or replaced roles on an in-use protocol, a role added to a protocol already present in the store, `mark.offset` ahead of the log end, or mismatched digest at `mark.offset - 1`—the host raises `StateMismatchError` instead of silently rebuilding. Several safe configuration upgrades preserve state automatically:
- **Empty log (`mark.offset == 0`) or unused protocol (`not state.has_rows(hash)`):** replacing or removing a protocol that has zero enactments updates `mark.roles` atomically without error.
- **Additive protocols:** adding strictly new protocol hashes not present in `mark.roles` preserves existing rows and updates `mark.roles` atomically.
- **Zero-downtime protocol upgrades (`v1` → `v2`):** replacing an in-use protocol with a new version sharing the same `protocol.name` restores `v1` from `state.protocols()` (or `host.protocol/1` on full replay) as a draining protocol alongside active `v2`.

A state store ahead of the log still indicates log data loss and raises `StateMismatchError`. When an operator intentionally replaces a log (e.g., from backup), they delete the state file so the next startup rebuilds it from the log. Opening a file that is not a valid SQLite state file (or an older schema version) raises `InvalidStateFileError`.

**Manual benchmark (2026-12-03):** 1,000 completed returns (9,336 log entries; 3.4 MB log file, 2.5 MB state file):

| Operation | `MemoryState` | `SqliteState` |
|---|---|---|
| Host startup | 834 ms (9,336 entries replayed) | 0.17 ms (1 entry verified) |
| Runtime cost per entry | 140 µs | 157 µs |
| Dispatcher initialization | Scans open rows | 0.08 ms |
| Full state rebuild from log | — | 0.90 s (~96 µs/entry) |

In-memory startup was 0.45 s prior to adding the `open` flag, because computing `open` queries the engine on every row write.

### State store rules

`tests/host/state_rules.py` verifies `STATE-1` through `STATE-6` against `StateStore` implementations.

| Rule | Guarantee |
|---|---|
| STATE-1 | A row reflects the last value written for its `(protocol, role, enactment)` key, stored whole. |
| STATE-2 | `rows()` returns a role's rows in the order its enactments began on this host; overwriting a row preserves its creation position. `open_rows()` reads only rows with `open=True`, and `parked()` reads only parked rows ordered by `parked_at`. |
| STATE-3 | `write(rows, mark)` persists all supplied rows and replaces the stored mark atomically, preserving every field of `Mark`. |
| STATE-4 | A newly created store returns `None` from `mark()`. Reopening a store returns the exact rows and mark last written. |
| STATE-5 | In `SqliteState`, a failed write rolls back both rows and mark. In `MemoryState`, stored rows are isolated copies unaffected by later caller mutations. |
| STATE-6 | In `SqliteState`, `create()` refuses an existing file (`FileExistsError`), and `open()` accepts only valid state files of the expected format (raising `FileNotFoundError` or `InvalidStateFileError` otherwise). |

## Host rules

`tests/host/test_host.py` and `tests/host/test_host_state.py` contain tests matching each rule ID below.

| Rule | Guarantee |
|---|---|
| HOST-1 | Every message accepted by the engine for a sender appends one `sent` entry. If the receiver is also hosted here, the message is delivered to the receiver's record and appends one `received` entry immediately afterward. |
| HOST-2 | Each role has an isolated record per enactment containing only messages it sent or received. |
| HOST-3 | Reconstructing a host from an existing log reproduces the exact records of the host that wrote it without appending any entries, except pending local deliveries under `HOST-11`. |
| HOST-4 | `turns()` returns a `Turn` for every enactment where the role has a record and at least one enabled message (templates plus role record). `opening()` returns the opening `Turn` for a role to start an enactment it has no record of, paired with an initial record. |
| HOST-5 | Transactions rejected by the engine are returned as the engine's outcome (`malformed`, `duplicate`, `refused`, `conflict`) in `SubmitResult` and write nothing to the log. |
| HOST-6 | Calls violating host/role ownership raise `ValueError` and write nothing: unknown role, unknown protocol, or a message whose declared sender is a different role. |
| HOST-7 | Envelopes are persisted verbatim. Passing a non-mapping envelope raises `ValueError` and changes nothing. |
| HOST-8 | Two separate hosts with separate logs exchanging messages produce the same per-role records as a single host running all roles. |
| HOST-9 | `receive()` tolerates late, out-of-order, and duplicate messages from other hosts; duplicate arrivals return `"duplicate"` in `ReceiveResult` and write nothing. |
| HOST-10 | `receive()` accepts only messages addressed to a role hosted by this host; messages for other roles raise `ValueError`. |
| HOST-11 | On startup, the host delivers any local-to-local `sent` message whose local receiver has not yet received it, appending a `received` entry for each so crashes between the two entries of `HOST-1` lose nothing. |
| HOST-12 | At most one host may write to a log at a time. If an append lands at an unexpected offset, the host raises `ConcurrentWriterError` and rejects all subsequent mutating calls. |
| HOST-13 | On replay, the host raises `InvalidLogEntryError` if any entry fails schema validation, references an unknown protocol or role, or is rejected by the role's record. |
| HOST-14 | Protocols with external parameters require a seed when starting an enactment. Every entry for that enactment carries the seed; subsequent calls must omit `seed` or pass an equal seed. |
| HOST-15 | Receiving a message from another host starts the enactment locally using the seed accompanying that message. |
| HOST-16 | Unused. Previously specified a polling `run` loop, superseded by log-driven dispatch below. |
| HOST-17 | A single `Host` instance is thread-safe. Each mutating call executes atomically under a lock so a `sent` entry and its local `received` entry remain adjacent in the log. |
| HOST-18 | Parked turns and releases are persisted as log entries and restored across restarts. Any message sent or received in that role's enactment record automatically clears its parked state. Parking a turn for an enactment with no record raises `ValueError`. |
| HOST-19 | Replay raises `InvalidLogEntryError` on invalid turn entries: wrong kind, wrong fields, unknown protocol or enactment, or releasing a turn that is not parked. |
| HOST-20 | A host with a `StateStore` resumes from its mark (reading only the single entry before `mark.offset` when caught up), reproduces identical records, and writes nothing if already caught up. A lagging state catches up incrementally, and a fresh state rebuilds from the full log and is reused on subsequent startups. |
| HOST-21 | Killing a host before any log append, before any state write, or at any startup step recovers cleanly to the rows of an uninterrupted run, with every message sent once and the state caught up to the log. |
| HOST-22 | Undelivered local sends are tracked via `mark.delivered`. On startup, sends from `mark.delivered` onward are re-offered to their local receivers, including across batched catch-up writes and crashes during redelivery. |
| HOST-23 | A state store that does not match the host's log or role set raises `StateMismatchError` and makes no changes (removed or swapped roles, a role added to a protocol already stored, log shorter than `mark.offset`, or mismatched entry digest before `mark.offset`). Adding strictly new protocols whose hashes were absent from `mark.roles` preserves existing rows and updates `mark.roles` atomically. |
| HOST-24 | `turn()`, `record()`, and `opening()` read a single row; `turns()` reads only open rows (`open_rows`); `Row.open` matches whether the engine reports enabled messages; `records()` reads every row for the role. |

## Log-driven dispatch

**A message is enabled when the role's record contains values for all of its inputs** (`charter` specification section 9.6, `TPL-3`). An actor is invoked only when its role has at least one enabled message. Inputs therefore define inter-role ordering: a role whose message requires `in workspace` is never invoked until a message binding `workspace` reaches its record. Nothing else delays dispatch.

**Information required by a downstream role travels in-band with messages.** When message B follows message A and needs data produced at A, that data (or a reference to it) must be carried in-band through the message rather than prepared asynchronously out-of-band and read back later, which introduces a race. Preparatory work that another role depends on therefore belongs to a protocol role whose message carries the result or reference; the dispatcher never waits for out-of-band log consumers ([record 0001](contributing/decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md)). Kindling iterations 5 and 6 demonstrate this directly: iteration 5 created workspaces in a log consumer and raced, whereas iteration 6 moved workspace creation into a service role (Kindling notes 024 and 029).

Dispatch is event-driven by the log rather than polled: a log entry updates a role's record, which triggers a dispatch, whose submitted transaction appends another log entry.

```text
log entry -> role record changes -> role has an enabled message -> actor invoked
    ^                                                                    |
    +------------------ submitted transaction appends an entry ----------+
```

`Dispatcher` takes a `Host`, a `FollowableLog` (`read`, `end`, `wait`), and initial `(protocol, role, actor)` registrations (`Registration`). Each `Actor` maps a `Turn` to a transaction or `None`. `Dispatcher` tails the log and keeps no durable state outside it.

`run()` is an async generator (`async for result in dispatcher.run(): ...`), treating async as first-class. An actor may be a coroutine function (awaited) or a synchronous function (invoked inline on the event loop). `Host` and `Log` methods are synchronous and short; blocking `log.wait()` calls run in a worker thread via `asyncio.to_thread`.

Dispatch controls *when* a role is invoked, never *whether* it chooses to send. A role that remains enabled after sending its own message is invoked again as long as the protocol permits. Preventing unbounded self-loops is the protocol author's responsibility.

### Dispatch rules

`tests/host/test_dispatch.py` contains a test matching each rule ID below.

| Rule | Guarantee |
|---|---|
| DISP-1 | On construction, the dispatcher captures the current log end and queues every role with an enabled non-parked message once per enactment. |
| DISP-2 | For each subsequent log entry, the entry's role is dispatched for that enactment if it has an enabled message. Any submitted transaction records the triggering entry's offset in `envelope["cause"]`. |
| DISP-3 | An actor returning `None` is not invoked again for that enactment until its record changes. |
| DISP-4 | Roles without an assigned actor are skipped. External submissions for those roles appear as normal log entries and trigger downstream roles. |
| DISP-5 | Dispatch never initiates new enactments. |
| DISP-6 | A role that remains enabled after sending its own message is invoked again. |
| DISP-7 | Creating a new dispatcher on the same host and log resumes cleanly from the log's current state. |
| DISP-8 | A transaction rejected by the engine is reported in `DispatchResult["submitted"]` without writing to the log; the actor is not invoked again until its record changes. |
| DISP-9 | Each actor must be registered for a hosted role, with at most one actor per role. |
| DISP-10 | `run(idle=...)` exits immediately at log end (`idle=0.0`), exits after `idle` seconds with no new entries (`idle > 0`), or runs indefinitely (`idle=None`). New log entries wake waiting dispatchers immediately. |
| DISP-11 | Multiple enactments progress independently; each dispatch targets the enactment named by its triggering entry. |
| DISP-12 | An actor is invoked at most once for a given record state, even if multiple entries updated the record before the dispatcher processed the first. |
| DISP-13 | An unclassified actor exception (not in `RetryPolicy` and with no `Fault` callback) propagates out of `run()`; a subsequent `run()` resumes past it. |
| DISP-14 | Both async and sync actor callables are supported. |
| DISP-15 | Transient failures are retried under `RetryPolicy` with exponential backoff, preserving `cause` and incrementing `attempt`. A message sent on a retry records `envelope["attempt"]`. `run()` and `pending()` do not exit while retries are scheduled. |
| DISP-16 | Once transient retries are exhausted, the turn is parked via `Host.park` and escalated via `escalate`. Parked turns are not dispatched again. |
| DISP-17 | Permanent failures park immediately on the first attempt. `RetryPolicy.kind` checks `permanent` before `transient`, allowing a permanent exception to subclass a transient one. |
| DISP-18 | `Dispatcher.release()` appends a `released` entry via the host and re-queues the turn as attempt 1. |
| DISP-19 | Parked turns remain parked across host and dispatcher restarts. A new dispatcher skips them and re-invokes `escalate` for each unreleased parked turn (turns released before the dispatcher starts are not escalated). |
| DISP-20 | A record change starts a new turn and resets its failure history. |
| DISP-21 | A record change cancels any scheduled retry for the prior record state and dispatches the new record immediately. |
| DISP-22 | A record change clears a parked turn and dispatches the role for the new record. |
| DISP-23 | Dispatcher startup reads only open rows (`turns()`) and parked rows (`parked()`), never scanning closed enactments. |
| DISP-24 | `assign()` and `unassign()` attach or detach actors dynamically while the dispatcher runs. Assigning an actor immediately queues all currently pending non-parked turns (including those that arrived earlier) and wakes an idle wait. Unassigning stops further dispatches and leaves turns pending until a new actor is assigned. |
| DISP-25 | If an actor registered with a `fault` callback raises an unclassified exception, the dispatcher unassigns the actor and invokes `fault(error)` without propagating out of `run()`. Nothing is written or parked; the turn remains pending for a future actor. |
| DISP-26 | `pending()` yields each due turn once as a `PendingDispatch` (`turn`, `cause`, `attempt`) in due order, invoking no actor and writing nothing. |
| DISP-27 | Single-flight per `TurnKey`: a `TurnKey` is yielded at most once until `complete()`, `fail()`, or `abort()` releases it. Record updates arriving while it is in flight are coalesced (`_dirty`) into one follow-up dispatch after completion—except when the active dispatch parks the turn, in which case the parked entry supersedes those updates until the record changes again. |
| DISP-28 | `complete()` and `fail()` apply the same envelope, retry, parking, escalation, and fault semantics as `DISP-2`, `DISP-15`–`DISP-17`, and `DISP-25`. Unhandled exceptions are re-raised while still releasing the `TurnKey`. |
| DISP-29 | `run()` dispatches sequentially by calling `execute()` for each `PendingDispatch` yielded by `pending()`. |
| DISP-30 | `abort()` cancels an in-flight dispatch without writing to the log, releases its `TurnKey`, and re-queues it with the same `cause` and `attempt`. If the role lost its actor before `execute()` runs, the actor is not invoked and the turn remains pending until an actor is assigned. |

### Single-flight dispatch

Enactments execute concurrently, while the host and dispatcher spawn no `asyncio` tasks themselves. See [dispatch-concurrency.md](dispatch-concurrency.md) for the concurrency design.

A **`TurnKey`** (`tuple[str, str, bytes]`) uniquely identifies one role in one enactment: `(protocol_hash, role, canonical_entry_keys_json)`—for example, `Refund/support` in return `R-1`. The dispatcher tracks active keys in `_in_flight` and concurrent record updates in `_dirty`. It decides *which* turns are pending and processes each outcome (submitting messages or applying `RetryPolicy`), leaving execution concurrency to the caller:

| `Dispatcher` method | Behavior |
|---|---|
| `pending(idle=0.0)` | Async generator that tails the log and yields each ready turn as a `PendingDispatch` (`{"turn", "cause", "attempt"}`), where `attempt` starts at 1 and increments after each failure. Invokes no actors and spawns no tasks. Adds the turn's `TurnKey` to `_in_flight` until `complete()`, `fail()`, or `abort()` is called. |
| `await execute(pending)` | Runs one complete dispatch: invokes the role's actor with `pending["turn"]`, then calls `complete()` on return, `fail()` on exception, or `abort()` on `asyncio.CancelledError` (re-raising cancellation). Returns `None` if the role was unassigned before execution. |
| `complete(pending, transaction)` | Submits a non-`None` transaction to `Host.submit` with `envelope` (`cause`, and `attempt` when > 1), releases the `TurnKey` from `_in_flight`, promotes any coalesced `_dirty` update, and returns a `DispatchResult`. |
| `await fail(pending, error)` | Applies `RetryPolicy` to schedule a retry or park and escalate the turn. For unclassified exceptions, invokes the role's `Fault` callback (unassigning the actor) or re-raises if none is registered. Releases the `TurnKey` in a `finally` block. |
| `abort(pending)` | Aborts an interrupted dispatch before the actor finishes: writes nothing, releases the `TurnKey`, and re-queues the turn with the same `cause` and `attempt`. |
| `run(idle=0.0)` | Async generator calling `await execute(pending)` sequentially for each item from `pending()`. Built-in driver when running without a separate runtime (`DISP-1`–`DISP-25`). |

**The caller of `pending()` controls concurrency.** `Dispatcher.run()` executes turns one at a time. `Runtime` spawns an `asyncio` task per `PendingDispatch`, allowing different `TurnKey`s (different enactments or different roles in the same enactment) to execute concurrently ([runtime.md](runtime.md)).

**Single-flight guarantee per `TurnKey`.** While a `TurnKey` is in `_in_flight`, `pending()` will not yield it again. If new log entries update that role's record while the dispatch is in flight, `_dirty` coalesces them so `pending()` yields the `TurnKey` once more after the active dispatch finishes, using the latest record.

**Stale-record submissions are safe.** If a role's record changes while its actor is executing, the actor may return a transaction built from the older record. `Host.submit` validates the transaction against the current record via the engine and rejects it if it is no longer enabled (`DISP-8`), after which the coalesced `_dirty` dispatch invokes the actor with the updated record.

**Single-threaded event loop.** All dispatches share one event loop and `Host` methods are synchronous, so two dispatches never mutate the host concurrently.

**Exit condition.** `pending()` does not exit while any `TurnKey` is in `_in_flight` or while any failed turn is waiting for a scheduled retry.

### Retries and parked turns

Failures are divided into transient failures—retried under a configurable policy—and permanent failures—escalated immediately to an operator.

A failed turn remains pending: dispatch may back off or park a turn, but it never decides to drop a role's enabled move.

```python
policy = RetryPolicy(transient=(...), permanent=(...), attempts=5, delay=1.0, factor=2.0, max_delay=60.0)
dispatcher = Dispatcher(host, log, actors, policy=policy, escalate=tell)

dispatcher.parked()                                            # currently parked turns
dispatcher.release(protocol, "support", {"returnId": "R-1"})   # operator releases turn for retry
```

| Failure class | Meaning | Dispatcher action |
|---|---|---|
| Transient | Retryable failure (temporary external error or non-deterministic model output). | Retries up to `attempts` total invocations with exponential backoff: `delay` seconds after attempt 1, multiplying by `factor` each attempt, capped at `max_delay`. |
| Permanent | Non-retryable without external intervention. | Parks the turn immediately. |
| Neither (fault) | Program bug in the actor. | Unassigns the actor and calls `fault(error)` if registered (`DISP-25`); otherwise propagates out of `run()`. |

The deployment supplies the `transient` and `permanent` exception tuples for third-party or actor-specific exceptions because the host has no knowledge of actor implementations. `tinderbox.actors` exports `TRANSIENT` and `PERMANENT` for its model-driven actors ([actors.md](actors.md)).

For application-defined errors, `tinderbox.host` also exports two marker base classes—`TransientError` and `PermanentError`—that every `RetryPolicy` classifies automatically without having to customize the policy tuple (`PermanentError` is checked before `TransientError`, so a permanent subclass of a transient error still parks immediately).

**Parked turns.** A turn is parked on a permanent failure or when transient retries are exhausted. The host persists a `parked` log entry ("Turn lifecycle entries" above), and the dispatcher invokes the deployment's `escalate` callback with the `Parked` payload:

```json
{"protocol": "sha256:8ad5…", "role": "support", "keys": {"returnId": "R-1"}, "cause": 1,
 "error": "ModelConnectionError", "why": "Connection error.", "reason": "exhausted", "attempts": 3}
```

Each failed dispatch is also reported in `DispatchResult["failed"]` as a `DispatchFailure`: `{"error", "why", "kind", "retry_after"}`, where `kind` is `"transient"`, `"permanent"`, or `"fault"`, and `retry_after` is the backoff delay in seconds or `None` if parked or faulted.

**`DispatchResult` and `SubmitResult` fields.** Listeners of `DispatchFinished` (and callers of `Dispatcher.run` / `execute`) receive a `DispatchResult` dictionary, whose `submitted` member holds a `SubmitResult` when the actor submitted a message:

| Type | Field | Meaning |
|---|---|---|
| `DispatchResult` | `cause` | Log offset that triggered the dispatch (`int \| None`). |
| `DispatchResult` | `protocol` | Protocol content hash (`str`). |
| `DispatchResult` | `role` | Unqualified role name (`str`). |
| `DispatchResult` | `keys` | Enactment entry keys (`dict[str, Any]`). |
| `DispatchResult` | `attempt` | 1-based attempt number (`int`). |
| `DispatchResult` | `submitted` | `SubmitResult` if the actor returned a transaction, else `None`. |
| `DispatchResult` | `failed` | `DispatchFailure` if the actor raised an exception, else `None`. |
| `SubmitResult` | `outcome` | Engine `decide()` outcome (`accepted`, `duplicate`, `refused`, `malformed`, or `conflict`). |
| `SubmitResult` | `offset` | Appended log offset when `accepted`, else `None`. |
| `SubmitResult` | `delivery` | `ReceiveResult` for local roles receiving the message, else `None`. |

**Clearing a parked turn.** A parked turn ends only when an operator calls `release()` (appending a `released` entry) or when a new message updates the role's record in that enactment. Restarting the dispatcher never retries parked turns automatically; instead, it re-invokes `escalate` for every unreleased parked turn in case the previous process crashed between logging the park entry and completing escalation.

### Dispatch design choices

| Choice | Rationale and trade-off |
|---|---|
| **The dispatcher tails the log rather than receiving callbacks from `Host`.** | Preserves "Everything runs by the log": the dispatcher is an ordinary log consumer and restarts cleanly. *Trade-off:* requires `read`, `end`, and `wait` (`FollowableLog`). |
| **`run()` dispatches sequentially in log order.** | Keeps standalone host execution simple and deterministic. *Trade-off:* under `run()`, a slow actor blocks other roles; concurrent deployments use `pending()` with one task per dispatch (see "Single-flight dispatch"). |
| **Single-flight granularity is one role in one enactment (`TurnKey`).** | Matches the dispatcher's existing turn key and allows two roles in the same enactment to work concurrently. *Alternative:* locking the entire enactment, which is simpler to reason about but slower. |
| **`pending()` is pull-based rather than spawning callbacks/tasks.** | The host is a component layer with no kernel dependency, so it cannot spawn tasks on the kernel's event bus. Letting the caller pull turns also gives the caller backpressure control. |
| **Engine-rejected transactions are reported and not retried.** | Retrying a malformed or refused transaction is an actor or operator decision. *Trade-off:* a role whose actor returns an invalid transaction waits until its record next changes. |
| **Unclassified actor exceptions abort `run()` unless a `Fault` callback is registered.** | Fails loudly on bugs. When `fault` is provided (as the runtime does per actor plugin, `DISP-25`), the error isolates to that actor's plugin without crashing the runtime. Transient/permanent model errors are configured by the deployment so components stay decoupled. |
| **Dispatcher-submitted messages carry `{"cause": n}` in `envelope`.** | Lets log readers trace which entry triggered each emitted message. |
| **Scheduled retries live in dispatcher memory, not in the log.** | Only turns requiring operator intervention (parked turns) are persisted. *Trade-off:* retry attempt counts do not survive process restarts; a restarted dispatcher treats an unparked retry as attempt 1. |
| **`Host` writes turn entries on behalf of `Dispatcher`.** | Preserves the single-writer invariant on the log (`HOST-12`). |
| **Escalation is at-least-once, not exactly-once.** | Because a process can crash between writing a `parked` entry and invoking `escalate`, a restarted dispatcher re-escalates existing parked turns. *Trade-off:* deployment escalation handlers must tolerate duplicate notifications. |
| **`RetryPolicy` is built into `tinderbox.host` with no third-party retry library.** | Waiting turns must not block other turns even under sequential `run()`, so retries are tracked as monotonic deadlines beside the log rather than sleeping inside an actor call. |
| **Backoff delays are deterministic (no jitter).** | Each host runs a single dispatcher, so there is no thundering herd of competing dispatchers. |

### Dispatch known limits

- **Releases require host-process access.** While running, operators release parked turns via `POST /parked/release`; when the deployment is stopped, operators run `python -m tinderbox.runtime release` ([runtime.md](runtime.md)).
- **No rate or cost limiting.** A role that the protocol keeps enabled indefinitely will be dispatched continuously as fast as its actor responds.
- **No built-in concurrency cap in `Dispatcher`.** `pending()` yields turns as fast as the caller pulls them; callers that want bounded concurrency enforce it themselves (in the runtime, via the `concurrency-limits` plugin; see [limits.md](limits.md)).
- **Rejected transactions wait.** A transaction rejected by the engine is not treated as a failed turn and is not retried by `RetryPolicy`.

`tests/host/test_stop_and_start.py` verifies crash recovery end-to-end: it runs `examples/returns-desk/desk.py` with two returns, kills the process after the fourth message, and starts a new process that completes both returns from the log without restarting either return or duplicating any message.

## Foundations in `charter`

Verified against `charter` commit `0955ceb`:

| Host invariant | `charter` basis |
|---|---|
| Records can be reconstructed from the log. | Note on `ENG-2`: retaining accepted outcomes allows rebuilding the record in any order. |
| Record state is independent of arrival order. | `UNI-1` (specification section 9.10). |
| Duplicate deliveries are no-ops. | `RCV-5`: returns `"duplicate"`. |
| One record per role, not one shared host record. | Note in section 9.3: merging multiple agents' messages into one record allows a role to send earlier than valid in the peer model. |
| One active host writer per log. | Principle 3: an agent sends from a single copy of its record. |

During startup replay, the host feeds every message entry through `engine.receive`. This re-checks parameter integrity (rejecting logs with conflicting values for a parameter under `HOST-13`) without re-checking what the sender knew at send time.

## Host design choices

| Choice | Rationale and trade-off |
|---|---|
| **One isolated record per role, even within one host.** | Guarantees identical behavior regardless of role placement so adding inter-host transport later changes no outcomes. *Trade-off:* local inter-role messages produce two log entries (`sent` and `received`). |
| **Log entries store a `charter` sent message plus its seed.** | Uses the wire message format so log consumers handle one schema. *Trade-off:* the seed is repeated in each entry. |
| **Actors do not initiate enactments; `opening()` is separate from `turns()`.** | A role able to open one enactment can always open another, so dispatching `opening()` would loop infinitely. Callers start enactments explicitly via `submit()`. |
| **Keep the `Log` port simple with no compare-and-swap append.** | Matches Kafka's append model; `Host` verifies contiguous offsets on return (`HOST-12`). *Trade-off:* concurrent writers are detected after appending rather than prevented (see Known limits). |
| **Ownership errors raise `ValueError` rather than returning an engine outcome.** | Reserves outcomes for `charter` engine results, matching `charter`'s own driver. |
| **The host does not compute enactment completion ("done").** | See "`done` is per-record, not per-enactment" below. |
| **`charter` is omitted from `pyproject.toml` dependencies.** | The `charter` name on PyPI belongs to another project; `charter` is installed from its local checkout. |
| **Store records in a `StateStore` flushed after log appends (2026-12-03).** | Keeps the log as the sole durability-critical write. *Trade-off:* adds one state write per host call and evaluates `engine.enabled()` to populate `Row.open`. |
| **Overwrite the full record JSON in each row update.** | Matches what the engine returns and enables single-row reads. *Trade-off:* an enactment of *n* messages rewrites its record *n* times (O(*n*²) bytes written). |
| **Flush state once per host call after all log entries of that call.** | Ensures every crash point recovers to an uninterrupted run with a single `mark.delivered` cursor. *Trade-off:* buffers rows modified during a call in memory until the call completes. |
| **Run `SqliteState` with `PRAGMA synchronous = NORMAL`.** | State is derived and safe to lose: a lagging state catches up from the synced log and can never outrun it. |
| **Refuse mismatched state with `StateMismatchError` instead of rebuilding automatically.** | Prevents masking log truncation or corruption. *Trade-off:* after restoring a log from backup, an operator must manually delete the old state file. |
| **Bind each state store to a specific log and role set.** | A host with five roles maintains different rows than one with two. *Trade-off:* adding a role requires rebuilding state from a fresh file. |
| **Default to `MemoryState` when no `StateStore` is passed.** | Preserves simplicity for tests and small scripts. *Trade-off:* default startup replays the entire log. |
| **Do not cache rows in memory between host calls.** | Guided by measurement: a keyed SQLite lookup took ~80 µs on first call. |

## Host known limits

- **Concurrent writers are detected, not prevented.** When `ConcurrentWriterError` fires, the offending entry has already been appended to the log after the other writer's entry. If that entry conflicts with a role's record, `HOST-13` rejects the log on the next startup.
- **No caller authentication in `Host`.** `Host.submit()` verifies that the named role is the declared sender of the message, not who invoked `submit()`. Caller authorization is enforced by the runtime using scoped tokens ([runtime.md](runtime.md)).
- **`MemoryState` holds all records in memory and replays the full log on startup.** Use `SqliteState` for large logs.
- **`host.undelivered` tracks only the current process lifetime.** A host resuming from a `StateStore` does not re-offer sends before `mark.delivered`, so messages rejected by a local receiver in an earlier process are not re-listed.
- **State-to-log verification checks one entry (`mark.offset - 1`).** Two logs identical through `mark.offset - 1` have identical derived state through that offset and pass verification.
- **Full state rebuilds scan the entire log.** At ~96 µs per entry as measured, rebuilding from 10 million entries takes several minutes, though this is a one-time rebuild.
- **Completed enactments retain their rows.** Under full retention, closed rows are neither dropped nor scanned by `turns()`.
- **Remote-receiver messages are logged as `sent` with no built-in transport.** Cross-host delivery is deferred to step 7 (`HOST-8` tests transport manually).
- **Local-to-local messages rejected by their receiver** are recorded in `host.undelivered` and returned in `SubmitResult["delivery"]`. Protocols verified safe by `charter` never hit this (`UNI-2`), and it is not covered by a dedicated test.

## `done` is per-record, not per-enactment

`charter`'s `done` predicate applies to a single record. In the returns desk example, once a return is refunded, the `customer` record is `done`, whereas `support`, `carrier`, and `payments` are not—none of them has observed every parameter required by the protocol. This is intrinsic to the peer model (`charter` notes on `DON-1`).

The host therefore does not expose an enactment-wide `done` check. Applications or log consumers that need a global completion view can fold all messages of an enactment across roles into a single combined record and query `done` on that record, as the returns desk example does.

## Undocumented `charter` internals used by the host

To compute an enactment's canonical key, the host normalizes each entry-key value using `charter.model.check.type_problem`, `charter.model.normal_form.normalize_value`, and `charter.model.identity.canonical_json`. Although these are public modules in `charter`'s reference implementation, the specification does not formalize their return contracts. A single `charter` helper—computing "the enactment of this message"—would eliminate all three imports; this remains an unsubmitted proposal for `charter`.
