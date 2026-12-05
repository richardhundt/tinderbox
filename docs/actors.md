# Actors

An actor acts as one role. It is handed a turn, and it gives a transaction or nothing. The engine decides.

**The word.** An actor is whatever takes part in a protocol as a role: a function, a person, a language model or a decision model. The word does not mean an actor of the actor model: a Tinderbox actor has no mailbox and no address, and the host's dispatcher calls it. Until 2026-12-05 an actor was called a *filler* (Richard: "they're acting as a role"). The package was `tinderbox.fillers`, this document was `fillers.md`, and the rules ACTOR-1 to ACTOR-6 were FILL-1 to FILL-6. Dated documents keep the old words.

**Status, 2026-12-02:** the turn, a person's form, the agent harness and the decision actor are built. The two actors that a model drives are on Pydantic AI, and an actor can be a coroutine. Richard has not reviewed the rules.

| Kind of actor | What it needs | State |
|---|---|---|
| A function | Nothing. The function is the actor, and the host's `Dispatcher` asks it. A coroutine function is awaited. | built |
| A person | A turn as an HTML form, and the post as a transaction. | built |
| A language model | The agent harness, on Pydantic AI: the model works with tools, which only read the knowledge base, then its answer is decoded as one message. | built |
| A decision model | The decision actor, on Pydantic AI: the model picks the message and each of its values, which are enumerations and Booleans. | built |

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
| `role` | The role that the actor acts as. |
| `templates` | The message templates of flint-lang that the role can send now in this enactment. One or more. |
| `record` | The record of the role for this enactment, in flint-lang's form. |

**Decided by Richard, 2026-12-02: an actor is handed its role's record beside its templates.** flint-lang's driver hands a mapper its templates alone, because its record has the messages of every role. Here the host keeps a record for each role, with only what the role sent or received. So the record shows an actor what its role has done, and nothing that its role has not seen.

A turn is data. The host makes it, and this piece reads it; neither imports the other.

## A person's form

```python
html = form(protocol, turn, action="/send", instructions={...})   # one <form> for each message
given = transaction(protocol, turn, posted_fields)                # what the person posted
```

`tests/actors/test_form.py` has a test for each rule, with the same number.

| Rule | |
|---|---|
| ACTOR-1 | A turn is checked before it is read: its four members, its protocol and its role. |
| ACTOR-2 | `form` gives one form for each message that the role can send. A form shows the keys of the message and the values that it reads, which are not inputs, and has one input for each value that the person supplies. The message and its keys are hidden fields. The HTML has no script and no style. |
| ACTOR-3 | An input is of a kind that follows the type of its value, as the table below says. Its `title` says the type in a few words. |
| ACTOR-4 | `transaction` makes a JSON value of each posted field by the type of its value. A box that is not ticked is `false`. An empty input of a value that can be null is `null`. |
| ACTOR-5 | What does not read as a value of its type is passed on as the text that was entered. The engine then answers `malformed`, with the place of each wrong value. |
| ACTOR-6 | The message and the keys of the transaction are the turn's, not the post's: a post that names no message of the turn is an error. A post cannot add a value or change one that the message reads. Each text in the HTML is escaped. |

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

`tests/actors/test_counter.py` runs it over HTTP: a page is fetched, its forms are read as a browser reads them, a form is posted, and the log has the message. A person approves a return and refunds it, with the customer, the carrier and payments going on between the two. A wrong amount comes back as the engine's answer on the page, and nothing is written.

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

## The agent harness

Built twice on 2026-12-02. The first build was Claude's: the standard library only, nested functions, the prompts written inline, and a provider of its own for chat completions. Richard, on seeing it:

- "Unlike the pure engine which serves as a reference implementation and I wanted to limit external dependencies, that is not a constraint for this project. FastAPI, Pydantic, Pydantic AI are all on the table."
- "Our `agent.py` makes too many assumptions about the prompts which are assembled inline, I can no control over that without editing the sources."
- "It's all nested functions and not really OO, so before we get too deep into the project, I'd prefer a more object oriented structure using familiar tools where appropriate (including not inventing our own OpenAI compatible provider, unless absolutely required)."
- And while it was being built again: "I would also lean toward async as first class (it's easier to call synchronous functions from coroutines, but the reverse isn't true)".

What is here is the second build, on Pydantic AI (2.77).

```python
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.usage import UsageLimits

model = OpenAIChatModel("the-model", provider=OpenAIProvider(base_url="http://host:8000/v1"))
support = AgentActor(protocol, model, brief="...", instructions={...}, tools=[order, policy],
                      prompts=Prompts(directory="deploy/prompts"), limits=UsageLimits(request_limit=8), attempts=3)
transaction = await support(turn)
Dispatcher(host, log, [(protocol, "support", support)], policy=RetryPolicy(transient=TRANSIENT, permanent=PERMANENT), escalate=tell)
```

From the outside `support` is an actor like any other: a turn in, a transaction out. It is a coroutine.

| Whose | What |
|---|---|
| Pydantic AI | The loop of requests and tool calls; the tools and the schemas of their arguments; the retries; the limits of usage; the model and its endpoint; the function model that the tests use. |
| Tinderbox, in `AgentActor` | The turn as a prompt; the schema of the decision, from flint-lang; the engine as the judge of an answer; the tools closed while the model decides. |
| The deployment | Each text that Tinderbox shows the model (`Prompts`); the tools; the limits; the model. |

A turn has two steps, and each is a run of a Pydantic AI agent.

| Step | The run | It ends |
|---|---|---|
| Work | `Agent(output_type=str)` with the tools and the deployment's `UsageLimits`. | When the model answers with no tool call, or at a limit. At a limit the model decides on what it has; when it has read and said nothing, the turn failed. |
| Decide | An agent made for the turn, on the conversation of the work: `NativeOutput` of one schema for each message that the role can send, `tool_choice` `none`, the tools shown and closed, and `accept` as its output validator. | When an answer is one of those messages and the engine accepts it. Until then the model is told why and asked again, `attempts` times in all; then `NoMessage`. |

There is no answer that sends nothing: the output has one schema for each message and no other.

### The classes

| Class | What | How a deployment changes it |
|---|---|---|
| `AgentActor` | The actor. `__call__(turn)` runs `context`, `work` and `decide`; `decide` uses `decider`, `output` and `accept`; `ran` is one run of an agent of Pydantic AI, gone through step by step so that what it did can be told. | A subclass overrides one step. |
| `Prompts` | The texts, each a Jinja template with a method of the same name. | `templates=`, `directory=`, or a subclass. |
| `TurnContext` | What a prompt and a tool read of a turn. It is the `deps` of each run, so a tool that takes a `RunContext` has the turn. | |
| `Offer`, `Supply` | A message that the role can send, as a prompt shows it, and a value that it supplies. | |
| `ClosedToolset` | The tools while the model decides: shown, and a call is answered with the `closed` prompt. | |
| `NoMessage` | The error of a turn in which the model gave no message. | |
| `capabilities=` | Pydantic AI's capabilities, for both runs of a turn: its own way to put something around a request to the model or a call of a tool. The runtime's plugin gives one that fires the kernel's events ([runtime.md](runtime.md), RUNTIME-13). | Any capability of Pydantic AI. |
| `Observe`, `AgUi` | Who is told what the model is sent and answers in a turn: a function of the turn and one event of AG-UI. `AgUi` makes the events from a run, one method for each thing ([trajectory.md](trajectory.md)). | `observe=`, and `events=` or a subclass of `AgUi`. |

A tool is a function, or anything else that Pydantic AI takes as a tool or a toolset. **A tool reads and changes nothing.** The harness cannot check that.

`tinderbox.tools.KnowledgeTools` is such a toolset: the knowledge service, read through the scopes of the role whose turn it is ([tools.md](tools.md)). It is not in this piece, which knows no knowledge base.

### The prompts

Each text is a file in `src/tinderbox/actors/templates/`. A deployment replaces one and edits no source.

```python
Prompts(templates={"decide": "Entscheide. ..."})     # the text of a template
Prompts(directory="deploy/prompts")                   # a folder; a template that it has not is Tinderbox's
class Ours(Prompts): ...                              # a method that does something else
```

| Template | When the model is shown it |
|---|---|
| `instructions` | With each request, as the system's: the role, the brief, how a turn goes. |
| `turn` | First: the record of the role, and each message that it can send. |
| `work` | After the turn, to begin the work. |
| `decide` | To ask for the decision. |
| `closed` | When the model calls a tool while it decides. |
| `refused` | When an answer is not taken; it has `why`. |

A template can name `role`, `protocol`, `brief`, `record`, `tools` (whether the role has any) and `offers`; an offer has `message`, `instruction`, `copy`, `reads` and `supplies`, each with a `name` and a `kind`. The filter `json` writes a value as JSON. A name that the context has not is an error, not an empty text.

**Three texts are Pydantic AI's and not in a template:** the frame that it puts around what a retry says ("Your previous response failed the application's validation …"), what it says of an answer that is not JSON, and the schema in the prompt for a model whose profile asks for that.

### The rules of the harness

`tests/actors/test_agent.py` has a test for each rule, with the same number. No test reaches a model: the model is Pydantic AI's `FunctionModel`, which answers with the replies of the test.

| Rule | |
|---|---|
| AGENT-1 | A turn in, a transaction out. The transaction is a message of the turn, and the engine accepts it as of the turn's record. |
| AGENT-2 | The first request has the role, the brief, the record, and each message that the role can send: its instruction, what to copy, what it reads, and the kind of each value that it supplies. The same turn gives the same request. |
| AGENT-3 | While the model works its tools are open. A tool call is answered with what the tool read, and the work ends when the model answers with no call. |
| AGENT-4 | The limits bound the work, and then the model decides on what it has. A reply whose tool calls a limit stopped is not in the conversation of the decision. A limit that stops the model before it has read or said anything is a failed turn (`UsageLimitExceeded`). With no request for the work the model decides at once, in one request. |
| AGENT-5 | The decision is held to one schema for each message that the role can send, each the schema that flint-lang publishes, with the tools as they were and `tool_choice` `none`. No alternative sends nothing. |
| AGENT-6 | A call of a tool while the model decides does not run. The model is told that its tools are closed. |
| AGENT-7 | An answer that is not JSON, not a message of the turn, or not accepted by the engine is not taken: the model is told why and asked again. After `attempts` answers it is `NoMessage`. |
| AGENT-8 | A deployment changes a prompt by a text, a folder or a method, and edits no source. A template that is not one, a folder that is not there, and a name that a template cannot use are errors. |
| AGENT-9 | A role with no tools has none in its requests, and its prompts do not speak of tools. |
| AGENT-10 | A subclass changes one step. A turn of another form is an error. |
| AGENT-11 | Over the wire, to an endpoint that speaks chat completions: the request of the decision has the same `tools` as the work, `tool_choice` `none`, and the schema as its `response_format`. |
| AGENT-12 | The returns desk runs to its end with the harness as support. |
| AGENT-13 | A model that gives no message is asked again under the dispatcher's policy, and then its turn is parked ([host.md](host.md), "A turn that failed"). |
| AGENT-14 | The errors of the actor are of two kinds, `TRANSIENT` and `PERMANENT`. A request that the endpoint refuses is permanent: over the wire, a 401 parks the turn at the first ask. |
| AGENT-15 | Who observes is told each thing that a turn did, in order, as events of AG-UI: each step and what the model is told in it, what the model is asked, each tool call with its arguments and its result, what the model wrote, and a decision that was refused with what the model was told. A step that began is told as ended, however it ended. With nobody to tell, the turn is the same. Who observes may be a coroutine function, and is awaited before the model is asked again. |

On the wire the schema of the decision is in Pydantic AI's form for one of several outputs: `{"result": {"kind": "Approve", "data": {...}}}`, where `data` is the transaction as flint-lang's schema has it. That is the form for two messages or more. When the role can send one message in its turn there is one output, which Pydantic AI does not wrap: the answer is the transaction itself, `{"protocol": "sha256:...", "message": "Patch1", "keys": {...}, "out": {...}}`, with no `result` around it. A model behind an endpoint is told the schema and need not know; a function model of a test reads which of the two it was given from `output_object` of the request's parameters.

### When a turn fails

`AgentActor` raises, and the dispatcher's policy says what becomes of the turn ([host.md](host.md), "A turn that failed"). The two lists are in `tinderbox.actors`:

| Error | Kind | Why |
|---|---|---|
| `NoMessage`: no answer to the decision was taken | Transient | A model does not answer the same twice (Richard, 2026-12-02: "LLMs are not deterministic"). |
| `UsageLimitExceeded`: a limit stopped the model before it had read or said anything | Transient | The same. In two runs with the same model, prompt and settings, one turn tripped a limit and the other did not. |
| `ModelAPIError` and what is under it: not reached, a timeout, a 5xx, overloaded, a rate limit | Transient | The endpoint recovers by itself. |
| `ModelRequestRejectedError` and what is under it: the key, the name of the model, the size of the context, the schema | Permanent | The request is wrong until somebody changes the configuration. |
| `ModelQuotaExceededError` | Permanent | Waiting does not fill a quota. |
| `Undecided`, and `Unsure` under it: a decision model's answers come to no message, or a pick has less than the probability that is asked for | Permanent | A decision model does not sample: for the same state it answers the same. So the turn goes to a person. |
| Any other error | Neither | A fault of the program; it ends the run of the dispatcher. |

The permanent errors are subclasses of `ModelAPIError`; the policy asks the permanent classes first. Beneath the policy, the client of the endpoint tries a request that was not answered twice more by itself, within one ask.

By hand, 2026-12-02: an endpoint that is not there was asked three times, half a second and a second apart, and then parked as `exhausted`; a path that the endpoint does not have (404) was parked at the first ask as `permanent`.

### The example, and a run against a model

`examples/returns-desk/agent_desk.py` puts a model at support, with two tools that read: the order, and the shop's policy.

```bash
python examples/returns-desk/agent_desk.py desk.sqlite --url http://host:8000/v1 --model the-model --returns 4 --show
```

Richard gave an endpoint of his for a test by hand (2026-12-02). No test of the suite reaches it. One run of the second build, four returns, the model `qwen3.8-flash-next-unsloth-ud-q5_k_xl` behind llama.cpp's server:

| | |
|---|---|
| Returns that ended | 4 of 4 |
| Turns of support | 7: three `Approve`, one `Reject` (the worn item, with the settlement `none`), two `Refund`, one `Escalate` (the order of 249.00) |
| Turns that failed | 0 |
| Tool calls | 16 |
| Time | 134 seconds |

Three things that the runs showed:

- **One reply of this model called the two tools about seventy times over.** `parallel_tool_calls=False`, a setting of Pydantic AI, ended that: the example sets it.
- **A limit of tool calls made the model decide on nothing.** With `tool_calls_limit=12` the reply of seventy calls was stopped and dropped, the model had read no order, and it refunded `0.00`. The engine accepted that: it is a `Decimal`. Since then such a turn fails and is asked again, and the example has no limit of tool calls unless one is given.
- **In the first build's run the `settlement` of a `Reject` was a sentence that made up an exchange window.** The schema holds an answer to what the charter says, and the charter says `String`. A value that must be one of a few is an enumeration in the charter.

### Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| Two runs of two agents, and not one run that changes in the middle. | Pydantic AI does not take an output type for one run of an agent that has an output validator, and the output of a decision is the turn's. So the agent of a decision is made for each turn. |
| The tools are closed by `ClosedToolset`, beside `tool_choice` `none`. | A probe showed that Pydantic AI runs a tool that a model calls in spite of `tool_choice` `none`. The platform's rule is that no tool runs. |
| Jinja for the templates, not Pydantic AI's own Handlebars strings. | A turn has lists, and Jinja is the template language that a Python programmer knows. The cost: one more dependency. |
| The engine is the one judge of an answer; Pydantic AI does not check it against the schema. | One place says what is wrong, with the place of each wrong value. An endpoint that holds the answer to the schema has checked it already. |
| No answer sends nothing. | Richard: the two steps are there "to remove the freedom from the model to return a response in prose which doesn't move the protocol forward". The cost: a message that the role should hold back is the protocol author's. |
| `limits` is Pydantic AI's `UsageLimits`, not a number of steps. | It bounds requests, tool calls and tokens, and it is a type that people know. |
| Anything that Pydantic AI calls unexpected behaviour of the model is `NoMessage`. | One error for a model that did not do its part. |
| The actor raises, and has two lists of its errors by kind. | The actors do not import the host: the deployment hands the lists to the dispatcher's policy. Any other error is a fault of the actor's program: it ends `run`, or under the kernel it fails the actor's own plugin ([runtime.md](runtime.md), ROLE-13). |

### Known limits

- **A failure that is asked again is not in the log.** A parked turn is ([host.md](host.md), "The entry of a turn").
- **A limit of requests after one tool call still lets the model decide on little.** Only a model that has read and said nothing is a failed turn.
- **Which model decided is not in the envelope**, and nothing counts tokens or cost. Pydantic AI has both; the receipt is not designed.
- **Pydantic AI prints a banner once in a process**, which names its maker's hosted service. `PYDANTIC_AI_NO_BANNER=1` ends it.
- **Pydantic AI moves fast**: 2.77 on the day of the build, with a new version most weeks. The project asks for `>=2.77`.
- **`counter.py` is still a server that is not a coroutine**, and gives the dispatcher a loop for each call. That is enough for actors that are functions.
- **The tools are the caller's.** Tinderbox has none of its own until there is a knowledge base.

**For a decision model** there is a second class on the same library: the next section.

## The decision actor

Built 2026-12-02 on Richard's word ("Build the decision-model handler"). What he had said of it before: "The decision model can only choose as far as I know. It can't generate text, so its choices would have to be defined as enumerations. I'd use the same ontology shape as in the `flint-platform` project."

```python
from pydantic_ai.models.system_one import SystemOneModel
from pydantic_ai.providers.system_one import SystemOneProvider

model = SystemOneModel("the-model", provider=SystemOneProvider(base_url="http://host:8001/v1"))
triage = DecisionActor(protocol, model, "triage", brief="...", instructions={...}, ontology=ontology, threshold=0.6)
transaction = await triage(turn)
```

A decision model writes no text. It is handed a state and typed questions about it, and it answers each with probabilities. `DecisionActor` asks one request for a turn:

| Question | Its name | Its kind |
|---|---|---|
| Which message the role sends, when it can send more than one. | `message` | A choice among the messages, each described by the deployment's instruction of it. |
| A value that is an enumeration. | `<message>.<value>` | A choice among its values, each described by the ontology. A value that can be null has an option `null`. |
| A value that is a `Boolean`. | `<message>.<value>` | Yes or no. Yes is `true` when its probability is a half or more. |

The message that the model picks is sent, with the values that the model picked for it; what it answered for another message is not read. There is no answer that sends nothing. The engine is asked before the transaction is given, as in the agent harness.

**A decision model cannot act as a role that supplies anything else.** A `String`, a `Decimal`, a key that the role mints: each is an error when the actor is made, with the name of each such value. That is why the actor is given its role.

### The ontology

The descriptions of the values come from an ontology, in the shape of the platform's (its `docs/ontology-shape.md`): `enumerations` is an object from a name to a list of `{"value", "description"}`.

```json
{"enumerations": {"Queue": [{"value": "billing", "description": "Invoices, charges, payments and refunds."},
                            {"value": "technical", "description": "The product does not work as it should."},
                            {"value": "account", "description": "Signing in, passwords, and changes to an account."}]}}
```

The charter has the values, and the ontology has what they mean. An enumeration of the ontology describes a value of the protocol when it has **exactly the same values**. With an ontology, each enumeration of the role must have one such, and only one: a value that one side has and the other has not is an error when the actor is made. With no ontology, no option is described.

### The prompts of a decision model

Three more templates in the same folder, replaced in the same three ways:

| Template | What it is |
|---|---|
| `state` | What the model judges: the role, the brief, and the record of the role. |
| `choose` | The question of which message. |
| `value` | The question of one value; it has `offer` and `supply`, and `supply.instruction` is the deployment's: `instructions` under `Message.value`, or under the name of the value. |

### The rules of the decision actor

`tests/actors/test_decision.py` has a test for each rule, with the same number. No test reaches a model: the model is a decision model of Pydantic AI whose backend is the test.

| Rule | |
|---|---|
| DEC-1 | A turn in, a transaction out that the engine accepts: the message that the model picked, with the values that it picked for it. One request for a turn. |
| DEC-2 | The request has the state, a question for the message, and a question for each value of each message. An enumeration is a choice with the descriptions of the ontology; a `Boolean` is yes or no. The instruction of a value is the deployment's, under `Message.value` first. |
| DEC-3 | A role that can send one message is not asked which. A value that can be null has an option for null. |
| DEC-4 | Only what the model answered for the message that it picked is read. |
| DEC-5 | With a threshold, a pick with less than that probability is `Unsure`, with the question and the probabilities: the message, a value, or yes or no, for which it is the probability of the answer that is taken. |
| DEC-6 | A role with a value that cannot be chosen is an error when the actor is made, with each such value. |
| DEC-7 | An enumeration of the ontology describes a value when it has exactly its values. None, or two, is an error; an ontology of another shape is an error. |
| DEC-8 | A deployment changes the state and the questions by templates, and edits no source. The settings of the actor go with the request. |
| DEC-9 | An answer that does not fit its question, and a choice that the engine does not accept, are `Undecided`. |
| DEC-10 | Over the wire, to an endpoint that speaks `/v1/systemone`: the request is a state and typed questions, and the answers are a transaction. A request that the endpoint refuses is permanent. |
| DEC-11 | Tickets are sorted by the dispatcher, and an unsure turn is parked at the first ask. |

### The example, and a run against a model

`examples/triage/` has a charter whose role `triage` supplies only enumerations and a Boolean, an ontology, and `triage.py`, which sorts five tickets.

```bash
python examples/triage/triage.py tickets.sqlite --url http://host:8001/v1 --model the-model --threshold 0.6
```

Richard gave a decision model of his for a test by hand (2026-12-02). No test of the suite reaches it. With `vllm-d3-Q4_K_M` behind llama.cpp's server:

| Ticket | Sent, with no threshold |
|---|---|
| Charged twice, asks for a refund | `Route`: billing, calm, urgent |
| The export crashes and the VAT return is due today | `Route`: technical, upset, urgent |
| A free cruise | `Close`: spam, calm |
| A password reset that never arrives | `Route`: account, calm, urgent |
| A leaking washing machine | `Close`: unrelated, calm |

Five turns took 4 seconds. With `--threshold 0.9`, two tickets were sent and three were parked, each for one value: `urgent` at 0.73 and at 0.54, and the tone of the spam at 0.77. It is one run of five tickets, not a measure of the model.

### Choices that Claude made

| Choice | Why, and what it costs |
|---|---|
| The actor calls `DecisionModel.decide` itself, and does not run a Pydantic AI agent. | Pydantic AI can turn an agent's output type into questions, but it refused the schema of a transaction, with its constants and its keys, and it words the questions itself. `decide` is its public call for one request, and each text stays a template of ours. A decision model has no tools, no loop and no retry, so an agent adds nothing here. |
| One request for a turn: the values of every message are asked beside which message. | One pass of the model. The cost: questions whose answers are not read. |
| An enumeration of the ontology is matched by its values, not by a name. | A charter's enumeration has no name. The cost: two enumerations of one ontology with the same values cannot both be used. |
| A threshold, off unless it is given. | The probabilities are what a decision model gives that a language model does not. The cost: one number for every question. |
| The probability of a pick is the model's probability of that option. | It says what it is. The answer's own `confidence` is not read. |
| `Undecided` is permanent. | A decision model does not sample, so another ask of the same state gives the same answer. A deployment that finds otherwise moves the class to the other list. |
| The actor is given its role. | To refuse, when it is made, a role that it cannot act as. The agent harness needs no such check. |
| `ModelActor` is the base of both actors. | The turn as a context for prompts is the same for both. |

### Known limits

- **Only enumerations and Booleans.** A number on a scale, which such a model can score, is not asked for: a charter has no type for it.
- **Nothing supplies a value that cannot be chosen.** A decision model cannot act as a role that also needs a label or a time, even when a function could give that value.
- **The probabilities are not kept.** They are in the error of an unsure turn, and so in its parked entry; for a message that is sent they are gone. The receipt is not designed.
- **One threshold for every question.**

## The agent harness: what Richard said before it was built

Claude asked how the language-model actor should reach a model, and Richard answered "Plug it in": the call of a model is a function that the caller gives. Claude then wrote an actor that makes one request for a turn and reads one answer. While it was being tested, Richard said more, 2026-12-02:

- "I chose the function abstraction because that's what it should be at the seam, but I do want LLM provider plugins too. OpenAI compatibility is standard (vLLM, SGLang, llama.cpp, etc.). The reason I want this is because for logic agents we can have /v1/systemone models (I'm running vllm-sr/d3 and kev on dev-1.local) as well as a Rete engine if we choose. However, the two-step dispatch with constrained decode is mandatory, so Tinderbox will also need to own the agent loop."
- "Tinderbox is essentially still an agent harness"

So the actor with one request is not what he wants, and it is not in the repository. What he asks for:

| | |
|---|---|
| The seam | A function: the call of a model. Decided. |
| Provider plugins | Functions for that seam that Tinderbox has itself. An endpoint that speaks OpenAI's chat completions is the standard one. |
| The agent loop | Tinderbox's own, in two steps. |
| A logic role | A model at such an endpoint can act as it, and so can a Rete engine. |

**The two steps, as the platform has them** (its records 0036 and 0056, read on 2026-12-02; they do not bind this project, and Richard has not said that every part comes over):

1. The agent works: it reads, calls its tools and answers in its own words. Its prompt names the messages that it can send and each value that they supply.
2. The agent takes one more turn, on the whole conversation, with the same prompt and the same tools in the request. Its tools are denied, and its answer is decoded as one of the messages that its role can send. A reply with a tool call is a failed decode, and no tool runs.

A budget of steps bounds the first; at the budget the second runs on what the agent has.

**The contract, in Richard's words** (2026-12-02, in a discussion; nothing is built from it yet). Claude had proposed that the seam is at the two steps, each with a contract of its own. His answer:

- "From the outside though, you're still expecting a filled template. The constrained decode is what fills the template."
- "The way I had it in my mind was the Work/Decide (or Propose/Dispose) two step process is encapsulated. In that sense it is still a function returning a filled template, not a stream of fragments or tool calls. It is only the LLM driven path that does this, and it is only because I want to remove the freedom from the model to return a response in prose which doesn't move the protocol forward - there's no point in proving liveness while hoping a non-deterministic model follows the prompt instructions. Combined with read-only tools it yields the property that system state cannot be mutated as a side-effect of tool calls, so that everything goes via the log."
- To the question of who supplies the free values of a logic role that a decision model acts as: "The ontology."

So the seam is the function that this note already has: a turn in, a filled template out. The two steps are inside the handler that a language model drives, and inside no other. Claude's proposal of a contract for each step is withdrawn.

**Two more answers of his, the same day.**

- On what he meant by "the ontology": "What I meant was that the ontology can define enumerations. The decision model can only choose as far as I know. It can't generate text, so its choices would have to be defined as enumerations. I'd use the same ontology shape as in the `flint-platform` project." In that shape an ontology has `enumerations` at its top level, each value with a description, and a predicate's type can name one (the platform's `docs/ontology-shape.md`, read 2026-12-02).
- On when a handler is called: "Yes, event-driven, not polled." Claude had put it as: a role is asked when its record changes, once for each change, and not in a loop until nothing moves. `hop` and `run` of the host poll; they are for functions, which can answer with nothing.

**Decided by Richard, 2026-12-02: dispatch runs by the log.** His words, after the exchange in the next paragraph: "Right so we can have a record change, which triggers a dispatch, which writes to the log, which changes the record, which triggers a dispatch... that works for me in this setting. It's still not `poll` until no more emissions. Same page? So everything still runs by the log. If that's the rule, then yes." The rule: an entry in the log changes the record of a role; a role that then has a message enabled is asked; what its handler sends is an entry. Dispatch may delay a turn, and it never chooses whether a role sends. Built the same day: `Dispatcher` of the host ([host.md](host.md), "Dispatch by the log"); `hop` and `run`, which polled, are gone.

**Which event, and whether dispatch may hold a role back** (the exchange that led to the decision above). Claude proposed that a role is asked only when a template appears that it did not have before, so that a role with a message that is always enabled does not send without end. Richard, 2026-12-02: "Isn't that a protocol modeling problem though? I might want to ping continuously. Look, I'm worried that by baking any behavioral constraints into the dispatch which aren't described in the language itself is going to make protocols behave in ways that weren't intended by the author. I'm undecided, but I'm leaning toward it being the protocol author's problem. I mean, how do we even solve this in general without changing what the protocols mean by leaking in details from the engine level?" Claude withdrew the proposal: it is such a constraint. What Claude put in its place, for him to accept or not: a role that has a message enabled is asked; dispatch may delay a turn and never chooses whether a role sends; a limit of rate or of cost is the operator's, is explicit, and is reported as data.

Claude had also offered a second reading of "the ontology", that the values are facts read from the knowledge base. He asked how the query for that would be derived. It cannot be derived from a decision model, which has no rules to read it from; it is withdrawn as an answer to who supplies a value.

**`/v1/systemone`**, read on 2026-12-02 from the documentation of llama.cpp's server on his machine: a decision model answers typed questions about a state (`choice`, `score`, or yes and no) and gives a probability for each answer. It writes no text and calls no tool.

**What was not designed then, and how it was settled.** Claude put its choices to Richard in a table, he answered "Yes, build it", and the first build followed the table: a request and a reply in the form of a chat completion, behind a function `call`, with a provider of Tinderbox's own. He did not want that build (the section above has his words), and the second has no such function: the model is Pydantic AI's `Model`, and the provider is Pydantic AI's. What stands from the table: the tools of the first step are the caller's; a failed decode is asked again and then `NoMessage`, which the dispatcher reports; no test reaches a model.
