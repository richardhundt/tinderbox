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

## Dispatch by the log

**Decided by Richard, 2026-12-02:** "we can have a record change, which triggers a dispatch, which writes to the log, which changes the record, which triggers a dispatch... […] It's still not `poll` until no more emissions. […] So everything still runs by the log."

```text
an entry in the log -> the record of a role changes -> the role has a message enabled -> its filler is asked
        ^                                                                                      |
        +------------------------------ what it sends is an entry <----------------------------+
```

A `Dispatcher` is made from a host, the log that the host writes, and fillers: a function for a role of a protocol, from a turn to a transaction or to nothing. It reads the log; it keeps nothing that the log does not give again.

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

### Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| The dispatcher reads the log, and is not called by the host at each append. | "Everything runs by the log": a dispatcher is a consumer like any other, and a new one goes on. The cost: it needs the log's `read`, `end` and `wait`. |
| One ask at a time, in the order of the log. | Simple, and the order is one that a reader of the log can follow. The cost: a slow filler delays every role. Dispatch may delay; it does not choose. |
| A transaction that is not accepted is reported and not tried again. | Trying again is a choice of the filler or of the operator. The cost: a role whose filler gave a wrong transaction waits for the next change of its record. |
| An error in a filler ends `run`. | Fail loud. |
| A message that a dispatcher submits has `{"cause": n}` as its envelope. | A reader of the log sees which entry led to which message. |

### Known limits

- **No limit of rate or of cost.** A role that the protocol lets send without end is asked without end, as fast as its filler answers.
- **No two asks at the same time.**
- **A transaction that is not accepted waits** (the third choice above).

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
