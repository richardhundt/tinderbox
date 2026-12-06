# The host

flint-lang's engine is pure: it is handed a record and gives an answer. A host is what keeps the records. It is the second piece of Tinderbox. It imports flint-lang and the standard library, and it takes any log that has `append` and `read`.

**Status, 2026-12-03:** built on 2026-12-02. On 2026-12-03 the records moved from the memory of the process to a state store, on Richard's word ("Read model is moving from in-memory to a store on the host"; "Build it"); see "The state" below. Richard has not reviewed the rules, nor the choices below.

## What it does

```python
host = Host(log, [(protocol, "customer"), (protocol, "support")], state)   # the roles that this host takes, and where it keeps their records

host.opening(hash, "customer", seed=None)    # the turn that begins an enactment, or None
host.submit("customer", transaction)         # the engine decides; an accepted message is in the log
host.turns(hash, "support")                  # a turn for each enactment: its templates, and the role's record
host.receive(sent)                           # a message from another host
host.record(hash, "support", keys)          # the record of one enactment
host.records(hash, "support")               # one record for each enactment; it reads them all

dispatcher = Dispatcher(host, log, actors)  # ask the actors as the log says
for asked in dispatcher.run(): ...           # to the end of the log
```

A host keeps **one record for each role and each enactment**, as flint-lang's peers do. That holds also for two roles that one host takes: a message from one to the other is sent from the one record and received in the other. So a role can send the same on a host that it shares as on a host of its own, and moving a role to another host changes no answer.

The log is what is true: each message that the engine accepts is an entry in it. The record of each role in each enactment is kept beside it, in a **state store**, where the host reads it by its key. The store is made from the log and can be made again from it.

## The turn

```json
{"protocol": "sha256:8ad5…", "role": "support", "templates": [...], "record": {...}}
```

A turn is what an actor is handed for one enactment: the message templates that the role can send now, and the record of the role. Richard decided on 2026-12-02 that an actor gets its role's record beside its templates. The record has only what the role sent or received (HOST-2), so it tells the actor nothing that its role has not seen. [actors.md](actors.md) has the form.

## The entry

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

| Member | |
|---|---|
| `form` | The name of this form. |
| `kind` | `sent`: the role sent the message. `received`: the role received it. |
| `role` | The role whose record has the message. A reader needs no protocol to know it. |
| `seed` | The seed of the record. Each entry has it, so each entry can be read alone. |
| `message` | A sent message of flint-lang (its section 9.9), with each value in its normal form. |
| `envelope` | The caller's. The host keeps it and does not read it. For a delivery inside the host it is `{"sent_at": n}`, the offset of the entry of the send. |

### The entry of a turn

**Decided by Richard, 2026-12-02:** to "Should a parked turn also be written to the log?": "Write it to the log".

```json
{"form": "host.turn/1", "kind": "parked",
 "protocol": "sha256:8ad5…", "role": "support", "keys": {"returnId": "R-1"},
 "cause": 1, "error": "ModelConnectionError", "why": "Connection error.", "reason": "exhausted", "attempts": 3}

{"form": "host.turn/1", "kind": "released",
 "protocol": "sha256:8ad5…", "role": "support", "keys": {"returnId": "R-1"}}
```

| Member | |
|---|---|
| `kind` | `parked`: the turn is not asked again until somebody acts. `released`: the operator has it asked again. |
| `protocol`, `role`, `keys` | The turn: the role, in the enactment that the value of each entry key names. |
| `cause` | The offset of the entry that led to the turn, or `null`. |
| `error`, `why` | The last failure: the name of its class, and what it says. |
| `reason` | `permanent`, or `exhausted` for a transient failure that the policy gave up. |
| `attempts` | How often the actor was asked. |

The host writes both, as it writes each entry: `Host.park`, `Host.release`. `Host.parked()` is the turns that are parked now. A turn is parked from its `parked` entry until its `released` entry, or until an entry of a message in the record of that role in that enactment: the record changed, so it is a new turn. So the parked turns follow from the log alone, and a host that starts again has the same.

An entry of a turn changes no record.

## The state

Richard, 2026-12-03, of a restart that read the whole log: "I just don't want full scans on startup. I'd like to have many millions of records. This is an append only system where the log is the source of truth. Full retention, no compaction." And, when the records in memory were named as what stood in the way: "we can't have them accumulate in memory, and putting them on disk doesn't change the semantics. It's something we should have done anyway."

A log is ordered by time, and a host is asked by enactment: a filled template names its enactment by its keys, and the host needs the record of that one. So the host has a read model beside the log.

```text
 submit / receive / park / release              turn, record, opening      one row, by its key
        │                                       turns                      the rows in which a role can send
        ▼                                       parked                     the rows with a parked turn
   the engine decides on the row's record
        │
        ▼
   log.append(entry)             the source of truth
        │
        ▼
   state.write(rows, mark)       the read model: once for each call, after its entries; safe to lose
```

**Words.** An *entry* is what the log holds. A *record* is flint-lang's: the state of one role in one enactment. A *row* is a record in the state store, with what the host keeps beside it.

| Member of a row | |
|---|---|
| `protocol`, `role`, `enactment` | Its key. `enactment` is the canonical JSON of the value of each entry key. |
| `record` | flint-lang's record of the role, whole. It is put in the place of the one before at each write. |
| `open` | Whether the role can send in it now. The engine says so when the row is written. |
| `parked`, `parked_at` | The parked turn, and the offset of its entry. |

| Member of the mark | |
|---|---|
| `offset` | The offset of the next entry of the log, which the rows do not have yet. |
| `digest` | A digest of the entry before it. By it a state is known to be of this log. |
| `roles` | The roles that the host takes, by the hash of their protocol. |
| `delivered` | The offset below which each send was offered to its receiver. It is `offset` but for a host that stopped between a send and its delivery, or in the middle of a start. |

The port is `StateStore`: `mark`, `get`, `rows`, `open_rows`, `parked`, `write`, `close`. Two stores have it.

| Store | Where the rows are | A host on it starts by |
|---|---|---|
| `MemoryState` | In the process. It is what a host has when it is given no state. | Reading its log from the start |
| `SqliteState` | One table in a SQLite file of its own | Reading from its log what the log has got since |

**At a start.** The host reads the entry before the mark, to know the log; then each entry from the mark on, into the record of its role; then it offers each send from `delivered` on to its receiver, which says `duplicate` when it has it. The state is written once for each 500 entries on the way, so a state that is made again from a long log never has more than that in memory.

**One write for each call, after its entries.** So a host that is killed at any point comes back to what an unbroken run has:

| The process dies | The log has | At the next start |
|---|---|---|
| Before the entry | Nothing | Nothing happened |
| After the send, before its delivery | The send | The send is read into its sender's record and offered to its receiver |
| After both entries, before the write of the state | Both | Both are read; the receiver says `duplicate` |
| After the write of the state | Both | Nothing to do |

`tests/host/test_host_state.py` kills a run before each of its entries and before each write of its state, and compares the rows.

**A state that does not fit is refused, and not made again** (`StateDoesNotFit`): it is of a host with other roles, the log ends before its mark, or the entry before its mark is another one. The second means that the log lost entries, and the log is what is true; a host that quietly made the state again would hide that. Whoever knows that the state is the wrong one deletes the file, and the next start makes it from the log.

**Measured by hand, 2026-12-03,** on this machine, with a thousand returns that ran to their end: 9,336 entries.

| | Records in memory | Records in a state file |
|---|---|---|
| A start | 834 ms: 9,336 entries read | 0.17 ms: one entry read |
| The run, for each entry | 140 µs | 157 µs |
| A dispatcher made on it | walks the open rows | 0.08 ms |
| A new state made from the log | | 0.90 s, about 96 µs an entry |

The files were 3.4 MB for the log and 2.5 MB for the state. A start in memory was 0.45 s before this build: a row now also says whether its role can send, which the engine is asked at each write.

| Rule | |
|---|---|
| STATE-1 | A row is what was last written for its key, whole. The key is the protocol, the role and the enactment. |
| STATE-2 | The rows of a role are in the order in which its enactments began here; a row that is written again keeps its place. The rows in which a role can send, and the rows with a parked turn in the order in which they were parked, are each read alone. |
| STATE-3 | A write puts its rows and its mark together. Each member of the mark is kept. |
| STATE-4 | A new store has no mark. A store is found again as it was written. |
| STATE-5 | For the SQLite store: a write that fails leaves the rows and the mark as they were. For the store in memory: a row that is kept is the store's own. |
| STATE-6 | For the SQLite store: the file is made once, and only a file that is a state is opened. |

## The rules

`tests/host/test_host.py` has a test for each, with the same number.

| Rule | |
|---|---|
| HOST-1 | Each message that the engine accepts for a sender is one entry of the kind `sent`. When its receiver is a role of this host, the message is given to the record of the receiver, and that is one entry of the kind `received`, next in the log. |
| HOST-2 | A role has a record of its own for each enactment, with the messages that it sent or received and no other. |
| HOST-3 | A host that is made from a log has the records of the host that wrote the log. It writes nothing, but for HOST-11. |
| HOST-4 | `turns` gives a turn for each enactment that a role has a record of and can send in: the message templates of that enactment, and the record of the role. `opening` gives the turn that begins an enactment that the role has no record of, with the record of an enactment before its first message. |
| HOST-5 | What the engine does not accept is returned as the engine's outcome (`malformed`, `duplicate`, `refused`, `conflict`), and nothing is written. |
| HOST-6 | A call that is not the role's is an error, and nothing is written: a role that the host does not take, a protocol that it was not given, a message that another role sends. |
| HOST-7 | An envelope is kept as it is given. An envelope that is not a JSON object is an error, and nothing changes. |
| HOST-8 | Two hosts with a log each, and the messages carried between them, have the records that one host with every role has. |
| HOST-9 | A message from another host can come late, in any order, and more than once. A second arrival is `duplicate`, and nothing is written. |
| HOST-10 | `receive` takes a message for a role of this host. For another role it is an error. |
| HOST-11 | When a host starts, it delivers each message that a role of it sent to a role of it and that the receiver does not have, and writes an entry for each. So a host that stopped between the two entries of HOST-1 loses nothing. |
| HOST-12 | A log has one host at a time. A host that finds its entry at another offset than it expected raises `NotAlone` and takes no further call. |
| HOST-13 | A host refuses, with `LogDoesNotFit`, a log with an entry that is not a host's, or that is of a protocol or a role that it was not given, or that the record of its role does not take. |
| HOST-14 | A protocol with external parameters has a seed. The seed begins an enactment at a host, and each entry of the enactment has it. After that it is left out, or it is equal. |
| HOST-15 | A message from another host begins an enactment here with the seed that comes with it. |
| HOST-16 | Not used. It was the rule of `run`, which asked the actors in a loop until none moved. Dispatch by the log took its place (below). |
| HOST-17 | Several threads can call one host. Each call is whole: a send and its delivery are next to each other in the log. |
| HOST-18 | A parked turn and its release are entries, and a host that starts again has the same parked turns. A message in the record of the role, sent or received, ends a parked turn. A turn of an enactment that the role has no record of is not parked. |
| HOST-19 | A host refuses an entry of a turn that does not fit: another kind, other members, a protocol or an enactment that it does not have, or a release of a turn that is not parked. |
| HOST-20 | A host on a state reads its log from where the state is: one entry, the one before the mark, when the state is level with the log. It has the records of the host that wrote the state, and writes nothing. A state that is behind is caught up, and a new state is made from the whole log; a state that was made so is taken at the next start. |
| HOST-21 | A host that is killed before any of its entries, before any write of its state, or at any step of a start, comes back to the rows of an unbroken run, with each message sent once and the state level with the log. |
| HOST-22 | A send that was not delivered is owed: the mark says from where. The next start offers each send from there on, also while it catches its state up in steps and when it is killed in the middle of the offering. |
| HOST-23 | A state that is not of this log and these roles is refused with `StateDoesNotFit`, and nothing changes: other roles, a log that ends before the mark, another entry before the mark. |
| HOST-24 | `turn`, `record` and `opening` read one row, and `turns` reads the rows in which the role can send and no other. A row says that its role can send exactly when the engine does. `records` reads every row of a role. |

## Dispatch by the log

**A message is enabled when the role's record has a value of each of its inputs** (flint-lang's specification, 9.6, TPL-3). A role is asked only when it has a message enabled. So an input is how a protocol orders two roles: a role whose message has `in workspace` is not asked before the message that binds `workspace` has reached it. Nothing else holds a role back.

**What a role needs when it acts comes with a message.** Richard, 2026-12-05: "when message B follows message A and information is needed at B, then that can be passed in-band. If you need to be able to read your writes out-of-band then you're racing, and should either do something at the time of A so that you can pass in a reference through to B, or pass through what you need so that B can initialize what you need. [...] Don't prepare something asynchronous in A and hope it's ready by the time B arrives." Work that another role depends on is therefore the work of a role, whose message carries the result or a reference to it. A deployment does not make a role wait for a consumer of the log ([record 0001](contributing/decisions/0001-the-dispatcher-does-not-wait-for-the-knowledge-base.md)). Kindling's iterations 5 and 6 are the case: the first made a workspace in a consumer and raced, and the second made it the work of a service role (its notes 024 and 029).

**Decided by Richard, 2026-12-02:** "we can have a record change, which triggers a dispatch, which writes to the log, which changes the record, which triggers a dispatch... […] It's still not `poll` until no more emissions. […] So everything still runs by the log."

```text
an entry in the log -> the record of a role changes -> the role has a message enabled -> its actor is asked
        ^                                                                                      |
        +------------------------------ what it sends is an entry <----------------------------+
```

A `Dispatcher` is made from a host, the log that the host writes, and actors: a function for a role of a protocol, from a turn to a transaction or to nothing. It reads the log; it keeps nothing that the log does not give again.

`run` is a coroutine: `async for asked in dispatcher.run(): ...` (Richard, 2026-12-02: "I would also lean toward async as first class"). An actor is a coroutine function, which is awaited, or a plain function, which is called where it stands. The host and the log are not coroutines: their calls are short, and the wait for an entry has a thread.

Dispatch decides when a role is asked. It never decides whether a role sends. A role that can send again after its own message is asked again, for as long as the protocol lets it: a protocol that lets a role send without end is its author's (Richard, the same day: "I'm leaning toward it being the protocol author's problem").

`tests/host/test_dispatch.py` has a test for each rule, with the same number.

| Rule | |
|---|---|
| DISP-1 | A dispatcher begins when it is made. It first asks each role that then had a message enabled, once for each enactment. |
| DISP-2 | After that, for each entry of the log from where it began, the role of the entry is asked, for the enactment of the entry, when it has a message enabled. The message that it sends names its cause: the envelope has the offset of that entry. |
| DISP-3 | An actor that gives nothing is not asked again until its record changes. |
| DISP-4 | A role with no actor is not asked. What somebody else submits for it is an entry like any other, and the roles that it reaches are asked. |
| DISP-5 | Dispatch does not begin an enactment. |
| DISP-6 | A role that can send again after its own message is asked again. |
| DISP-7 | A new dispatcher on the same log goes on from what the log has. |
| DISP-8 | What the engine does not accept is reported with the ask, and nothing is written. The actor is not asked again until its record changes. |
| DISP-9 | An actor is given for a role that the host takes, one for a role. |
| DISP-10 | `run` ends at the end of the log, or waits a given time for an entry, or does not end. An entry wakes it. |
| DISP-11 | Several enactments go on side by side, and each ask is for the enactment of the entry that caused it. |
| DISP-12 | An actor is asked once for a record, also when two entries made it before the dispatcher came to the first. |
| DISP-13 | An error that the policy does not name, of an actor that was given with no `fault`, comes out of `run`, and a second `run` goes on after it. |
| DISP-14 | An actor is a coroutine function or a plain one. |
| DISP-15 | A transient failure is asked again under the policy, later each time. Each ask is of the same turn and names the same cause; a message that comes at a later ask says at which, in its envelope. `run` does not end while a turn waits. |
| DISP-16 | A transient failure that the policy gives up is parked: the host writes an entry for it, and the operator is told. A parked turn is not asked again. |
| DISP-17 | A permanent failure is parked at the first ask. The permanent classes are asked first, so a permanent class can be a subclass of a transient one. |
| DISP-18 | The operator releases a parked turn: the host writes an entry for that, and the turn is asked as one that did not fail. |
| DISP-19 | A parked turn stays parked for a new host and a new dispatcher on the same log. The new dispatcher does not ask it, and tells the operator of it again; a turn that was released before the dispatcher runs is not told. |
| DISP-20 | A change of the record is a new turn: what failed before is not counted. |
| DISP-21 | A turn that waits to be asked again is dropped when its record changes: the role is asked for the new record. |
| DISP-22 | A parked turn is a new turn when its record changes: it is not parked any more, and the role is asked. |
| DISP-23 | A dispatcher that begins reads the rows in which a role can send and the parked ones, and no other row. |
| DISP-24 | A role is given its actor, and the actor is taken away, while the dispatcher runs. An actor that comes is asked each turn that its role is owed, also one that arose before it came, so the order in which actors come does not matter. An actor that is given while the dispatcher waits ends the wait. When the actor has gone, its role is not asked, and its turns are owed. |
| DISP-25 | An actor that was given with a `fault` and raises an error which the policy does not name is withdrawn, and the fault is called with the error. The error does not come out of `run`. Nothing is written and nothing is parked: the turn is owed, and an actor that is given again is asked it. |
| DISP-26 | `due` gives each due turn once, with its cause and the number of its ask, in the order in which turns become due. It asks nobody and writes nothing. |
| DISP-27 | A lane is given out once until its ask is ended, failed or dropped. When the record changes meanwhile, the turn is given once more after that, whatever the number of entries that changed it. An ask that ends parked is the exception: the log has the turn as parked after those changes, so it is not given until the record changes again. |
| DISP-28 | `ended` and `failed` do what an ask does in DISP-2, DISP-15 to DISP-17 and DISP-25: the message with its envelope, the wait and the next ask, the parking and the telling, the fault. An error that nobody takes is raised again, and the lane is free all the same. |
| DISP-29 | `run` asks one turn at a time: `answered` for each turn of `due`. |
| DISP-30 | An ask that is cut before its actor answered is dropped: nothing is written, and the turn is given out again with the same cause and the same number. A turn whose role has lost its actor is not asked, and is owed until an actor comes. |

### Lanes

**Decided by Richard, 2026-12-05 and 2026-12-06:** enactments run side by side, and the host starts no `asyncio` task for an ask. His words are in [dispatch-concurrency.md](dispatch-concurrency.md), the design note that this section was built from.

A **lane** is one role in one enactment: `Refund/support` in the return R-1. The dispatcher decides which turn is due. After an ask it handles the outcome: it submits the actor's message, or it applies the retry policy to the actor's error. It does not decide how the asks run. Each of these is a method:

| Method of `Dispatcher` | What it does |
|---|---|
| `due()` | An async generator. It reads the log and gives out each turn that is due as a `Due`: the turn, the offset of the entry that caused it, and `attempt`, which is 1 for the first ask of a turn and one more after each failure. It calls no actor and starts no `asyncio` task. The lane of a turn that it gives out is taken until `ended`, `failed` or `dropped` is called. |
| `await answered(due)` | One whole ask. It calls the lane's actor with the turn, and then calls `ended` or `failed`. It returns `None` when the role has no actor any more. It calls `dropped` when it is cancelled. |
| `ended(due, transaction)` | The actor answered. The dispatcher submits the transaction with its envelope and frees the lane. |
| `await failed(due, error)` | The actor raised. By the policy the turn waits to be asked again, or the host parks it and the operator is told. An error that the policy does not name is a fault: the dispatcher calls the `fault` function that the actor was given with (DISP-25), or raises the error again when there is none. The lane is free. |
| `dropped(due)` | The ask was cut before the actor answered. Nothing is written, the lane is free, and `due` gives the turn out again with the same `attempt`. |
| `run()` | An async generator: `answered` for each turn of `due`, one at a time. It is the driver for a host that has no runtime. DISP-1 to DISP-25 describe it. |

**The caller of `due` decides how the asks run.** `run` asks one turn and waits for the answer before it takes the next. The runtime starts an `asyncio` task for each turn that `due` gives, so asks of different lanes are open at the same time ([runtime.md](runtime.md), "Asks at the same time").

**A lane has one ask at a time.** While a lane is taken, `due` does not give its turn out again. When the record of the lane changes meanwhile, `due` gives the turn once more after the ask has ended, for the record as it is then.

**An actor can answer from an old record.** The record of a lane can change while its ask is open. The engine checks the actor's message at `submit` as it checks any other, and refuses one that is no longer enabled (DISP-8). The role is then asked for the new record.

**No lock is needed.** Every ask runs on one event loop, and the host's calls are plain functions. So two asks are never inside the host at the same moment.

**`due` does not end while a lane is taken,** or while a turn that failed waits to be asked again.

### A turn that failed

**Decided by Richard, 2026-12-02:** "We should have transient failures and permanent failures. Transient should be retried under some policy. Permanent should escalate somehow to an operator." And, to Claude's proposal of a policy in the dispatcher and a list of parked turns: "Okay, build the retry policy and the escalation".

A turn that failed is still owed an ask: dispatch may delay a turn, and it never chooses whether a role sends.

```python
policy = RetryPolicy(transient=(...), permanent=(...), attempts=5, delay=1.0, factor=2.0, longest=60.0)
dispatcher = Dispatcher(host, log, actors, policy=policy, escalate=tell)

dispatcher.parked()                                   # the turns that are parked now
dispatcher.release(protocol, "support", {"returnId": "R-1"})   # the operator: ask it again
```

| Kind | What it is | What the dispatcher does |
|---|---|---|
| Transient | Another ask can go well. The cause is outside the turn and clears with time, or the turn went through a model, whose answer is not the same twice. | Asks again, `attempts` times in all, after `delay` seconds and then `factor` times longer each time, never longer than `longest`. |
| Permanent | Another ask cannot go well until somebody changes something. | Parks the turn at once. |
| Neither | A fault of the program. | The error comes out of `run`. |

The deployment says which classes of error are of which kind, because the host does not know the actors. `tinderbox.actors` has the two lists for its agent harness ([actors.md](actors.md)).

**Parked** is a turn that is not asked again until somebody acts: a permanent failure, or a transient one that the policy gave up. The host writes an entry for it ("The entry of a turn", above). `escalate` is a function of the deployment; it is called for each turn that is parked, with what the entry has:

```json
{"protocol": "sha256:8ad5…", "role": "support", "keys": {"returnId": "R-1"}, "cause": 1,
 "error": "ModelConnectionError", "why": "Connection error.", "reason": "exhausted", "attempts": 3}
```

Each ask that failed is also in what `run` gives: `{"error", "why", "kind", "again"}`, where `again` is the seconds until the next ask, or `null` when the turn is parked.

**What ends a parked turn.** The operator's `release`, which is an entry too. A change of the record of the role, which is a new turn. Nothing else: a new dispatcher does not ask a parked turn. It tells the operator of each again, because a process can end between the entry and the telling.

### Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| The dispatcher reads the log, and is not called by the host at each append. | "Everything runs by the log": a dispatcher is a consumer like any other, and a new one goes on. The cost: it needs the log's `read`, `end` and `wait`. |
| `run` asks one turn at a time, in the order of the log. | The host by itself stays simple, and the order is one that a reader of the log can follow. The cost: under `run` a slow actor delays every role. Until 2026-12-06 `run` was the only driver; the runtime now asks each lane in a task of its own ("Lanes"). Dispatch may delay; it does not choose. |
| A lane is a role in an enactment. | It is the key that the dispatcher already had for a turn, so two roles of one enactment can work at the same time. *The other way:* one ask for each enactment at a time, which is simpler to reason about and slower. |
| `due` is pulled by its caller; the dispatcher calls nothing back. | The host is a piece and knows no kernel, so it cannot start a task where the kernel's events are. Its caller can. The caller also sets the pace, because it takes the next turn when it wants one. |
| A transaction that is not accepted is reported and not tried again. | Trying again is a choice of the actor or of the operator. The cost: a role whose actor gave a wrong transaction waits for the next change of its record. |
| An error in an actor ends `run`, unless the policy names its class as a failed turn, or the actor was given with a `fault` to call. | Fail loud. With a `fault`, the error goes to whoever gave the actor, which under the kernel is the actor's own plugin (DISP-25). A model that gave no message, or an endpoint that was not reached, is not a fault of the program: the deployment says which classes those are, and the pieces need not know each other. |
| A message that a dispatcher submits has `{"cause": n}` as its envelope. | A reader of the log sees which entry led to which message. |

| A turn that waits to be asked again is in the dispatcher, not in the log. | Only what needs a person is kept: a parked turn. The cost: the count of asks does not outlive the process, and a new dispatcher asks such a turn as one that did not fail. |
| The host writes the entries of turns, and the dispatcher asks it to. | A log has one writer, and it is the host. |
| The operator is told at least once, not once. | A process can end between the entry and the telling, so a dispatcher that starts tells again. The cost: the function of the deployment hears of a turn more than once. |
| The policy is a class of the host, with no library behind it. | A turn that waits must not hold the others, also under `run`, which asks one turn at a time: it is a list of due times beside the log, not a loop around a call. |
| A wait is the same each time for the same count; nothing random is added. | One host has one dispatcher. |

### Known limits

- **A release is made in the process of the host.** From outside it, an operator's `POST /parked/release` reaches the runtime while it runs, and `python -m tinderbox.runtime release` is for a deployment that does not run ([runtime.md](runtime.md)).
- **No limit of rate or of cost.** A role that the protocol lets send without end is asked without end, as fast as its actor answers.
- **`due` gives turns out as fast as its caller takes them.** The dispatcher has no limit on the lanes that are taken. A caller that wants fewer asks open holds them itself; under the runtime a plugin does ([limits.md](limits.md)).
- **A transaction that is not accepted waits** (the third choice above). It is not a failed turn, and the policy does not ask for it again.

`tests/host/test_stop_and_start.py` is the test of the step: `examples/returns-desk/desk.py` runs in a process with two returns, the process is killed after its fourth message, and a new process ends both returns from the log. It begins no return again and sends each message once. Since dispatch runs by the log, the new process asks first the roles that had a message enabled when the old one was killed.

## What it rests on, in flint-lang

Read at flint-lang `0955ceb`.

| What the host does | Rests on |
|---|---|
| A record is made again from the log. | The note of `ENG-2`: a caller that keeps the accepted outcomes can make the record again, in any order. |
| The record does not depend on the order of arrival. | `UNI-1` (section 9.10). |
| A second delivery changes nothing. | `RCV-5`: `duplicate`. |
| One record for each role, not one for the host. | The note of section 9.3: a record with the messages of several agents is not those agents with a record each; a role can send earlier there. |
| One host for a log. | Principle 3: an agent sends from one copy of its record. |

When it starts, a host gives each entry to the record as a message that arrives (`receive`). So the test of a second value is made again for each entry, and a log that has two values for one parameter is refused (HOST-13). What the sender knew when it sent is not tested again.

## Choices that Claude made

Each is for Richard to change.

| Choice | Why, and what it costs |
|---|---|
| One record for each role, also on one host. | One behaviour wherever a role runs; the transport of step 7 then changes no answer. The cost: a message between two roles of one host is two entries. |
| The entry has a sent message of flint-lang, and its seed. | It is the form that travels, so a reader of the log needs one form. The cost: the seed is written with each entry. |
| An actor does not begin an enactment. `opening` is apart from `turns`. | A role that can begin one enactment can always begin another, so an actor that is asked would begin them without end. Who begins one calls `submit`. |
| The log port stays as it is: no append that depends on the end. | Kafka has none. A host checks the offset that each append returns (HOST-12). The cost is below. |
| A call that is not the role's is an error, not an outcome. | An outcome is the engine's word. flint-lang's driver does the same. |
| The host does not say whether an enactment is done. | See below. |
| The dependency on flint-lang is not in `pyproject.toml`. | The name `flint` on a package index is not ours. flint-lang is installed from its checkout. |
| The records are rows of a state store, written after the entry (2026-12-03). | See "The state". The log stays the one write whose loss matters. The cost: each call is one write more, and a row also says whether its role can send, which the engine is asked at each write. |
| The record of a row is put in the place of the one before, whole. | It is what the engine hands back, and a read is one row. The cost: an enactment of n messages writes its record n times, so the bytes grow with the square of n. |
| One write of the state for each call of the host, after the entries of the call. | Then each point at which a process can die comes out as an unbroken run, with one number for what is owed. The cost: within a call the host holds the rows that the call changed. |
| The state file is not synced at each write. | It is safe to lose: a state that is behind is caught up. It cannot be ahead of a log that is synced. |
| A state that does not fit is refused, not made again. | See above. The cost: after a log is restored from a backup, the operator deletes the state by hand. |
| A state is of a log and of a set of roles. | The rows of a host with five roles are not the rows of one with two. The cost: a deployment that takes one role more starts from a new state. |
| A host with no state keeps its rows in memory. | Each test and each example of before runs as it did. The cost: the default reads the whole log at a start. |
| No rows are kept in memory between two calls. | Measure first: a read by key was 80 µs at the first call. |

## Known limits

- **A second writer is found, not prevented.** The entry that shows it is already in the log, at the other writer's back. HOST-13 then refuses the log at the next start if a record does not take that entry.
- **Who calls is not checked here.** `submit` checks that the role sends the message. It does not know who the caller is. The runtime does, for a caller from outside: a token for a role acts as that role, and the entry says who sent it ([runtime.md](runtime.md), "Somebody from outside").
- **With no state store, every record is in memory, and a start reads the whole log.** That is `MemoryState`, the default.
- **`host.undelivered` is since the host was made.** A host on a state does not offer again a send from before its mark, so what a receiver did not take in an earlier process is not listed again.
- **A state knows its log by one entry,** the one before its mark. Two logs that are equal up to there are the same log to it, and they have the same rows up to there.
- **Making a state again reads the whole log.** About 96 µs an entry as measured: some minutes for ten million entries. It is the one full read.
- **A finished enactment keeps its row.** Full retention: the row is not read again, and it is not dropped.
- **A message to a role of another host is sent and goes nowhere.** It is an entry of the kind `sent`; carrying it is step 7. The test of HOST-8 carries by hand.
- **A message between two roles of one host that the receiver does not take** is kept in `host.undelivered` and returned by `submit`. For a protocol that is shown safe there is none (flint-lang's `UNI-2`). There is no test of it.

## "Done" is not one answer

flint-lang's `done` is about the record that is given. In the returns desk, after a return that is refunded, the record of the customer is done and the records of support, the carrier and payments are not: none of them has seen each value that the protocol asks for. That is the peer model, and flint-lang says so (the notes of `DON-1`).

So the host does not answer it. The example answers it from the log: it gives each message of a return to one record, whichever role had it, and asks `done` of that record. A consumer of the log can do the same.

## What the host uses of flint-lang that its specification does not name

To find the record of a message, the host needs the name of the enactment: the value of each entry key, in its normal form. It makes that with `flint.model.check.type_problem`, `flint.model.normal_form.normalize_value` and `flint.model.identity.canonical_json`. They are public modules of the reference, and no rule of the specification says what they return. One function in flint-lang, "the enactment of this message", would take the three out of here. That is a proposal for flint-lang and is not made there.
