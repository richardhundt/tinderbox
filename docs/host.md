# The host

flint-lang's engine is pure: it is handed a record and gives an answer. A host is what keeps the records. It is the second piece of Tinderbox. It imports flint-lang and the standard library, and it takes any log that has `append` and `read`.

**Status, 2026-12-02:** built. Richard has not reviewed the rules, nor the choices below.

## What it does

```python
host = Host(log, [(protocol, "customer"), (protocol, "support")])    # the roles that this host takes

host.opening(hash, "customer", seed=None)    # the turn that begins an enactment, or None
host.submit("customer", transaction)         # the engine decides; an accepted message is in the log
host.turns(hash, "support")                  # a turn for each enactment: its templates, and the role's record
host.receive(sent)                           # a message from another host
host.records(hash, "support")                # one record for each enactment

dispatcher = Dispatcher(host, log, fillers)  # ask the fillers as the log says
for asked in dispatcher.run(): ...           # to the end of the log
```

A host keeps **one record for each role and each enactment**, as flint-lang's peers do. That holds also for two roles that one host takes: a message from one to the other is sent from the one record and received in the other. So a role can send the same on a host that it shares as on a host of its own, and moving a role to another host changes no answer.

A record is not stored. Each message that the engine accepts is an entry in the log, and a record is the entries of its role and its enactment, taken in again when the host starts.

## The turn

```json
{"protocol": "sha256:8ad5…", "role": "support", "templates": [...], "record": {...}}
```

A turn is what a filler is handed for one enactment: the message templates that the role can send now, and the record of the role. Richard decided on 2026-12-02 that a filler gets its role's record beside its templates. The record has only what the role sent or received (HOST-2), so it tells the filler nothing that its role has not seen. [fillers.md](fillers.md) has the form.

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
| `attempts` | How often the filler was asked. |

The host writes both, as it writes each entry: `Host.park`, `Host.release`. `Host.parked()` is the turns that are parked now. A turn is parked from its `parked` entry until its `released` entry, or until an entry of a message in the record of that role in that enactment: the record changed, so it is a new turn. So the parked turns follow from the log alone, and a host that starts again has the same.

An entry of a turn changes no record.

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
| HOST-16 | Not used. It was the rule of `run`, which asked the fillers in a loop until none moved. Dispatch by the log took its place (below). |
| HOST-17 | Several threads can call one host. Each call is whole: a send and its delivery are next to each other in the log. |
| HOST-18 | A parked turn and its release are entries, and a host that starts again has the same parked turns. A message in the record of the role, sent or received, ends a parked turn. A turn of an enactment that the role has no record of is not parked. |
| HOST-19 | A host refuses an entry of a turn that does not fit: another kind, other members, a protocol or an enactment that it does not have, or a release of a turn that is not parked. |

## Dispatch by the log

**Decided by Richard, 2026-12-02:** "we can have a record change, which triggers a dispatch, which writes to the log, which changes the record, which triggers a dispatch... […] It's still not `poll` until no more emissions. […] So everything still runs by the log."

```text
an entry in the log -> the record of a role changes -> the role has a message enabled -> its filler is asked
        ^                                                                                      |
        +------------------------------ what it sends is an entry <----------------------------+
```

A `Dispatcher` is made from a host, the log that the host writes, and fillers: a function for a role of a protocol, from a turn to a transaction or to nothing. It reads the log; it keeps nothing that the log does not give again.

`run` is a coroutine: `async for asked in dispatcher.run(): ...` (Richard, 2026-12-02: "I would also lean toward async as first class"). A filler is a coroutine function, which is awaited, or a plain function, which is called where it stands. The host and the log are not coroutines: their calls are short, and the wait for an entry has a thread.

Dispatch decides when a role is asked. It never decides whether a role sends. A role that can send again after its own message is asked again, for as long as the protocol lets it: a protocol that lets a role send without end is its author's (Richard, the same day: "I'm leaning toward it being the protocol author's problem").

`tests/host/test_dispatch.py` has a test for each rule, with the same number.

| Rule | |
|---|---|
| DISP-1 | A dispatcher begins when it is made. It first asks each role that then had a message enabled, once for each enactment. |
| DISP-2 | After that, for each entry of the log from where it began, the role of the entry is asked, for the enactment of the entry, when it has a message enabled. The message that it sends names its cause: the envelope has the offset of that entry. |
| DISP-3 | A filler that gives nothing is not asked again until its record changes. |
| DISP-4 | A role with no filler is not asked. What somebody else submits for it is an entry like any other, and the roles that it reaches are asked. |
| DISP-5 | Dispatch does not begin an enactment. |
| DISP-6 | A role that can send again after its own message is asked again. |
| DISP-7 | A new dispatcher on the same log goes on from what the log has. |
| DISP-8 | What the engine does not accept is reported with the ask, and nothing is written. The filler is not asked again until its record changes. |
| DISP-9 | A filler is given for a role that the host takes, one for a role. |
| DISP-10 | `run` ends at the end of the log, or waits a given time for an entry, or does not end. An entry wakes it. |
| DISP-11 | Several enactments go on side by side, and each ask is for the enactment of the entry that caused it. |
| DISP-12 | A filler is asked once for a record, also when two entries made it before the dispatcher came to the first. |
| DISP-13 | An error of a filler that the policy does not name comes out of `run`, and a second `run` goes on after it. |
| DISP-14 | A filler is a coroutine function or a plain one. |
| DISP-15 | A transient failure is asked again under the policy, later each time. Each ask is of the same turn and names the same cause; a message that comes at a later ask says at which, in its envelope. `run` does not end while a turn waits. |
| DISP-16 | A transient failure that the policy gives up is parked: the host writes an entry for it, and the operator is told. A parked turn is not asked again. |
| DISP-17 | A permanent failure is parked at the first ask. The permanent classes are asked first, so a permanent class can be a subclass of a transient one. |
| DISP-18 | The operator releases a parked turn: the host writes an entry for that, and the turn is asked as one that did not fail. |
| DISP-19 | A parked turn stays parked for a new host and a new dispatcher on the same log. The new dispatcher does not ask it, and tells the operator of it again; a turn that was released before the dispatcher runs is not told. |
| DISP-20 | A change of the record is a new turn: what failed before is not counted. |
| DISP-21 | A turn that waits to be asked again is dropped when its record changes: the role is asked for the new record. |
| DISP-22 | A parked turn is a new turn when its record changes: it is not parked any more, and the role is asked. |

### A turn that failed

**Decided by Richard, 2026-12-02:** "We should have transient failures and permanent failures. Transient should be retried under some policy. Permanent should escalate somehow to an operator." And, to Claude's proposal of a policy in the dispatcher and a list of parked turns: "Okay, build the retry policy and the escalation".

A turn that failed is still owed an ask: dispatch may delay a turn, and it never chooses whether a role sends.

```python
policy = RetryPolicy(transient=(...), permanent=(...), attempts=5, delay=1.0, factor=2.0, longest=60.0)
dispatcher = Dispatcher(host, log, fillers, policy=policy, escalate=tell)

dispatcher.parked()                                   # the turns that are parked now
dispatcher.release(protocol, "support", {"returnId": "R-1"})   # the operator: ask it again
```

| Kind | What it is | What the dispatcher does |
|---|---|---|
| Transient | Another ask can go well. The cause is outside the turn and clears with time, or the turn went through a model, whose answer is not the same twice. | Asks again, `attempts` times in all, after `delay` seconds and then `factor` times longer each time, never longer than `longest`. |
| Permanent | Another ask cannot go well until somebody changes something. | Parks the turn at once. |
| Neither | A fault of the program. | The error comes out of `run`. |

The deployment says which classes of error are of which kind, because the host does not know the fillers. `tinderbox.fillers` has the two lists for its agent harness ([fillers.md](fillers.md)).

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
| One ask at a time, in the order of the log. | Simple, and the order is one that a reader of the log can follow. The cost: a slow filler delays every role. Dispatch may delay; it does not choose. |
| A transaction that is not accepted is reported and not tried again. | Trying again is a choice of the filler or of the operator. The cost: a role whose filler gave a wrong transaction waits for the next change of its record. |
| An error in a filler ends `run`, unless the policy names its class as a failed turn. | Fail loud. A model that gave no message, or an endpoint that was not reached, is not a fault of the program: the deployment says which classes those are, and the pieces need not know each other. |
| A message that a dispatcher submits has `{"cause": n}` as its envelope. | A reader of the log sees which entry led to which message. |

| A turn that waits to be asked again is in the dispatcher, not in the log. | Only what needs a person is kept: a parked turn. The cost: the count of asks does not outlive the process, and a new dispatcher asks such a turn as one that did not fail. |
| The host writes the entries of turns, and the dispatcher asks it to. | A log has one writer, and it is the host. |
| The operator is told at least once, not once. | A process can end between the entry and the telling, so a dispatcher that starts tells again. The cost: the function of the deployment hears of a turn more than once. |
| The policy is a class of the host, with no library behind it. | The dispatcher asks one turn at a time in the order of the log, so a turn that waits must not hold the others: it is a list of due times beside the log, not a loop around a call. |
| A wait is the same each time for the same count; nothing random is added. | One host has one dispatcher. |

### Known limits

- **A release is made in the process of the host.** Whoever reads the log can list the parked turns: `python -m tinderbox.log read` shows the entries. There is no command that releases one from outside, because the log has one writer.
- **No limit of rate or of cost.** A role that the protocol lets send without end is asked without end, as fast as its filler answers.
- **No two asks at the same time.**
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
| A filler does not begin an enactment. `opening` is apart from `turns`. | A role that can begin one enactment can always begin another, so a filler that is asked would begin them without end. Who begins one calls `submit`. |
| The log port stays as it is: no append that depends on the end. | Kafka has none. A host checks the offset that each append returns (HOST-12). The cost is below. |
| A call that is not the role's is an error, not an outcome. | An outcome is the engine's word. flint-lang's driver does the same. |
| The host does not say whether an enactment is done. | See below. |
| The dependency on flint-lang is not in `pyproject.toml`. | The name `flint` on a package index is not ours. flint-lang is installed from its checkout. |

## Known limits

- **A second writer is found, not prevented.** The entry that shows it is already in the log, at the other writer's back. HOST-13 then refuses the log at the next start if a record does not take that entry.
- **Who calls is not checked.** `submit` checks that the role sends the message. It does not know who the caller is. That is open point 6 of the founding note.
- **Every record is in memory, and a start reads the whole log.**
- **A message to a role of another host is sent and goes nowhere.** It is an entry of the kind `sent`; carrying it is step 7. The test of HOST-8 carries by hand.
- **A message between two roles of one host that the receiver does not take** is kept in `host.undelivered` and returned by `submit`. For a protocol that is shown safe there is none (flint-lang's `UNI-2`). There is no test of it.

## "Done" is not one answer

flint-lang's `done` is about the record that is given. In the returns desk, after a return that is refunded, the record of the customer is done and the records of support, the carrier and payments are not: none of them has seen each value that the protocol asks for. That is the peer model, and flint-lang says so (the notes of `DON-1`).

So the host does not answer it. The example answers it from the log: it gives each message of a return to one record, whichever role had it, and asks `done` of that record. A consumer of the log can do the same.

## What the host uses of flint-lang that its specification does not name

To find the record of a message, the host needs the name of the enactment: the value of each entry key, in its normal form. It makes that with `flint.model.check.type_problem`, `flint.model.normal_form.normalize_value` and `flint.model.identity.canonical_json`. They are public modules of the reference, and no rule of the specification says what they return. One function in flint-lang, "the enactment of this message", would take the three out of here. That is a proposal for flint-lang and is not made there.
