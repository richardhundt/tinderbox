# Fillers

A filler fills one role. It is handed a turn, and it gives a transaction or nothing. The engine decides.

**Status, 2026-12-02:** the turn and a person's form are built. The agent harness, for a role that a language model fills, is not built; the last section says what Richard asked for. Richard has not reviewed the rules.

| Kind of filler | What it needs | State |
|---|---|---|
| A function | Nothing. The function is the filler, and the host's `Dispatcher` asks it. | built |
| A person | A turn as an HTML form, and the post as a transaction. | built |
| A language model | An agent harness: a tool loop, then a final turn whose answer is decoded as one message. | not built |

## The turn

```json
{"protocol": "sha256:8ad5…",
 "role": "support",
 "templates": [{"protocol": "sha256:8ad5…", "message": "Approve", "keys": {"returnId": "R-1"},
                "in": {"item": "Trail Runner shoes, size 44", "reason": "A full size too small"},
                "supply": ["decision", "label"]}],
 "record": {"protocol": "sha256:8ad5…", "seed": {}, "entry": {"returnId": "R-1"}, "cells": [...]}}
```

| Member | |
|---|---|
| `protocol` | The hash of the protocol. |
| `role` | The role that the filler fills. |
| `templates` | The message templates of flint-lang that the role can send now in this enactment. One or more. |
| `record` | The record of the role for this enactment, in flint-lang's form. |

**Decided by Richard, 2026-12-02: a filler is handed its role's record beside its templates.** flint-lang's driver hands a mapper its templates alone, because its record has the messages of every role. Here the host keeps a record for each role, with only what the role sent or received. So the record shows a filler what its role has done, and nothing that its role has not seen.

A turn is data. The host makes it, and this piece reads it; neither imports the other.

## A person's form

```python
html = form(protocol, turn, action="/send", instructions={...})   # one <form> for each message
given = transaction(protocol, turn, posted_fields)                # what the person posted
```

`tests/fillers/test_form.py` has a test for each rule, with the same number.

| Rule | |
|---|---|
| FILL-1 | A turn is checked before it is read: its four members, its protocol and its role. |
| FILL-2 | `form` gives one form for each message that the role can send. A form shows the keys of the message and the values that it reads, which are not inputs, and has one input for each value that the person supplies. The message and its keys are hidden fields. The HTML has no script and no style. |
| FILL-3 | An input is of a kind that follows the type of its value, as the table below says. Its `title` says the type in a few words. |
| FILL-4 | `transaction` makes a JSON value of each posted field by the type of its value. A box that is not ticked is `false`. An empty input of a value that can be null is `null`. |
| FILL-5 | What does not read as a value of its type is passed on as the text that was entered. The engine then answers `malformed`, with the place of each wrong value. |
| FILL-6 | The message and the keys of the transaction are the turn's, not the post's: a post that names no message of the turn is an error. A post cannot add a value or change one that the message reads. Each text in the HTML is escaped. |

| The type of a value | Its input |
|---|---|
| `String` | A text input. It is not required: a `String` can be empty. |
| `Integer`, `Float` | A number input. |
| `Boolean` | A box to tick. |
| `Date` | A date input. |
| An enumeration | A choice of its values. |
| `Decimal`, `DateTime`, `Duration`, `URI`, `UUID`, `Bytes`, a reference | A text input, required. |
| A list, a struct, `JSON` | A text area that takes JSON. |
| A value that can be null | The same input, not required; for a `Boolean`, a choice of nothing, true and false. |

The kind of an input follows the JSON Schema that flint-lang publishes for the message (`flint.adapters.schemas`), not the model of the protocol.

### The example

`examples/returns-desk/counter.py` serves the returns desk with one role at a web page and the other roles as functions.

```bash
python examples/returns-desk/counter.py desk.sqlite --role support --port 8765
```

`tests/fillers/test_counter.py` runs it over HTTP: a page is fetched, its forms are read as a browser reads them, a form is posted, and the log has the message. A person approves a return and refunds it, with the customer, the carrier and payments going on between the two. A wrong amount comes back as the engine's answer on the page, and nothing is written.

### Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| Plain HTML: no script, no style, no check in the browser but `required`. | The engine is the judge, and it names the place of each wrong value. The cost: a wrong value is found after the post. |
| A `String` that can be null and is left empty is `null`. | One input cannot say both. The cost: a person cannot enter the empty text for such a value. |
| A value that does not read as its type is passed on, not refused here. | One place says what is wrong: the engine. |
| The example has no sign-in. | It is an example. Who may submit as a role is open point 6 of the founding note. |

### Known limits

- **A list, a struct and `JSON` are typed as JSON text.** There is no input for each field of a struct.
- **A `DateTime` is typed as text**, in the form that flint-lang takes. A browser's own input for a date and a time has no time zone.
- **Nobody has looked at the page in a browser.** The tests read it with an HTML parser.

## The agent harness: asked for, not built

Claude asked how the language-model filler should reach a model, and Richard answered "Plug it in": the call of a model is a function that the caller gives. Claude then wrote a filler that makes one request for a turn and reads one answer. While it was being tested, Richard said more, 2026-12-02:

- "I chose the function abstraction because that's what it should be at the seam, but I do want LLM provider plugins too. OpenAI compatibility is standard (vLLM, SGLang, llama.cpp, etc.). The reason I want this is because for logic agents we can have /v1/systemone models (I'm running vllm-sr/d3 and kev on dev-1.local) as well as a Rete engine if we choose. However, the two-step dispatch with constrained decode is mandatory, so Tinderbox will also need to own the agent loop."
- "Tinderbox is essentially still an agent harness"

So the filler with one request is not what he wants, and it is not in the repository. What he asks for:

| | |
|---|---|
| The seam | A function: the call of a model. Decided. |
| Provider plugins | Functions for that seam that Tinderbox has itself. An endpoint that speaks OpenAI's chat completions is the standard one. |
| The agent loop | Tinderbox's own, in two steps. |
| A logic role | Can be filled by a model at such an endpoint, or by a Rete engine. |

**The two steps, as the platform has them** (its records 0036 and 0056, read on 2026-12-02; they do not bind this project, and Richard has not said that every part comes over):

1. The agent works: it reads, calls its tools and answers in its own words. Its prompt names the messages that it can send and each value that they supply.
2. The agent takes one more turn, on the whole conversation, with the same prompt and the same tools in the request. Its tools are denied, and its answer is decoded as one of the messages that its role can send. A reply with a tool call is a failed decode, and no tool runs.

A budget of steps bounds the first; at the budget the second runs on what the agent has.

**The contract, in Richard's words** (2026-12-02, in a discussion; nothing is built from it yet). Claude had proposed that the seam is at the two steps, each with a contract of its own. His answer:

- "From the outside though, you're still expecting a filled template. The constrained decode is what fills the template."
- "The way I had it in my mind was the Work/Decide (or Propose/Dispose) two step process is encapsulated. In that sense it is still a function returning a filled template, not a stream of fragments or tool calls. It is only the LLM driven path that does this, and it is only because I want to remove the freedom from the model to return a response in prose which doesn't move the protocol forward - there's no point in proving liveness while hoping a non-deterministic model follows the prompt instructions. Combined with read-only tools it yields the property that system state cannot be mutated as a side-effect of tool calls, so that everything goes via the log."
- To the question of who supplies the free values of a logic role that a decision model fills: "The ontology."

So the seam is the function that this note already has: a turn in, a filled template out. The two steps are inside the handler that a language model drives, and inside no other. Claude's proposal of a contract for each step is withdrawn.

**Two more answers of his, the same day.**

- On what he meant by "the ontology": "What I meant was that the ontology can define enumerations. The decision model can only choose as far as I know. It can't generate text, so its choices would have to be defined as enumerations. I'd use the same ontology shape as in the `flint-platform` project." In that shape an ontology has `enumerations` at its top level, each value with a description, and a predicate's type can name one (the platform's `docs/ontology-shape.md`, read 2026-12-02).
- On when a handler is called: "Yes, event-driven, not polled." Claude had put it as: a role is asked when its record changes, once for each change, and not in a loop until nothing moves. `hop` and `run` of the host poll; they are for functions, which can answer with nothing.

**Decided by Richard, 2026-12-02: dispatch runs by the log.** His words, after the exchange in the next paragraph: "Right so we can have a record change, which triggers a dispatch, which writes to the log, which changes the record, which triggers a dispatch... that works for me in this setting. It's still not `poll` until no more emissions. Same page? So everything still runs by the log. If that's the rule, then yes." The rule: an entry in the log changes the record of a role; a role that then has a message enabled is asked; what its handler sends is an entry. Dispatch may delay a turn, and it never chooses whether a role sends. Built the same day: `Dispatcher` of the host ([host.md](host.md), "Dispatch by the log"); `hop` and `run`, which polled, are gone.

**Which event, and whether dispatch may hold a role back** (the exchange that led to the decision above). Claude proposed that a role is asked only when a template appears that it did not have before, so that a role with a message that is always enabled does not send without end. Richard, 2026-12-02: "Isn't that a protocol modeling problem though? I might want to ping continuously. Look, I'm worried that by baking any behavioral constraints into the dispatch which aren't described in the language itself is going to make protocols behave in ways that weren't intended by the author. I'm undecided, but I'm leaning toward it being the protocol author's problem. I mean, how do we even solve this in general without changing what the protocols mean by leaking in details from the engine level?" Claude withdrew the proposal: it is such a constraint. What Claude put in its place, for him to accept or not: a role that has a message enabled is asked; dispatch may delay a turn and never chooses whether a role sends; a limit of rate or of cost is the operator's, is explicit, and is reported as data.

Claude had also offered a second reading of "the ontology", that the values are facts read from the knowledge base. He asked how the query for that would be derived. It cannot be derived from a decision model, which has no rules to read it from; it is withdrawn as an answer to who supplies a value.

**`/v1/systemone`**, read on 2026-12-02 from the documentation of llama.cpp's server on his machine: a decision model answers typed questions about a state (`choice`, `score`, or yes and no) and gives a probability for each answer. It writes no text and calls no tool.

**Not designed:** the form of a request and a reply at the seam; what the tools of the first step are, before there is a knowledge base; what becomes of a failed decode; how a provider plugin is tested when no test calls a real model.
