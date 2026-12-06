# Actors

An actor implements one protocol role. The host invokes the actor with a turn, the actor returns a transaction (or nothing), and the engine decides whether to accept it.

**Terminology.** An actor is any participant acting as a protocol role: a Python function, a human using an HTML form, a language model, or a decision model. This is not the actor model of concurrency—a Tinderbox actor has no mailbox and no address, and the host's `Dispatcher` invokes it directly.

Both model-driven actors are built on Pydantic AI, and any actor may be an async coroutine function.

| Actor kind | Implementation | Status |
|---|---|---|
| Function | None required. The function itself is the actor, invoked by the host's `Dispatcher`. Coroutine functions are awaited. | Built |
| Human-driven role | Renders a turn as HTML forms (`form`) and parses a form submission into a transaction (`transaction`). | Built |
| Language model | `AgentActor` on Pydantic AI: the model gathers context with read-only tools, then produces a constrained transaction matching one available message. | Built |
| Decision model | `DecisionActor` on Pydantic AI: the model selects a message and each outgoing value from enumerations and Booleans. | Built |

## The turn

```json
{"protocol": "sha256:8ad5…",
 "role": "support",
 "templates": [{"protocol": "sha256:8ad5…", "message": "Approve", "keys": {"returnId": "R-1"},
                "in": {"item": "Trail Runner shoes, size 44", "reason": "A full size too small"},
                "supply": ["decision", "label"]}],
 "record": {"protocol": "sha256:8ad5…", "seed": {}, "entry": {"returnId": "R-1"}, "cells": [...]}}
```

| Field | Description |
|---|---|
| `protocol` | Content hash of the protocol. |
| `role` | Name of the acting role. |
| `templates` | Non-empty list of flint-lang message templates the role can currently send in this enactment. |
| `record` | The role's local record for this enactment, in flint-lang's format. |

**An actor receives its role's record alongside its templates.** flint-lang's driver passes a mapper its templates alone because flint-lang's record contains messages from every role. Tinderbox maintains a separate record per role containing only what that role sent or received, so passing the record shows the actor what its role has done without exposing messages it has not seen.

A `Turn` is plain data: the host constructs it and `tinderbox.actors` consumes it without either package importing the other. The `tinderbox.actors` package (and `tinderbox.host` for the three value helpers) exports helper functions for working with turns and parameter schemas:

- `validate_turn(protocol, turn)` verifies that `turn` has the exact four `Turn` keys, matches `protocol.content_hash`, names a declared role of `protocol`, contains a non-empty `templates` list, and carries a mapping `record`.
- `template_of(turn, message, keys)` looks up the template matching `message` and canonicalized `keys`, or returns `None`.
- `template_values(template)` merges `template["keys"]` and `template["in"]` into one dictionary so callers can read `@key` parameters and non-key `in` parameters uniformly without remembering which sub-mapping holds a given input.
- `record_values(record)` merges `record["entry"]` (`@key` bindings) with all `cell["values"]` in `record["cells"]`.
- `turn_values(turn, message=None)` returns `template_values(template)` for a named enabled message (raising `KeyError` if absent), or merges `record_values(turn["record"])` with every enabled template's `keys` and `in` bindings when `message` is omitted.
- `is_nullable(schema)` reports whether a flint-lang parameter JSON Schema allows `null`.
- `describe_schema(schema)` formats a concise human- and model-readable type description from a parameter JSON Schema.

## Human-driven roles (HTML forms)

```python
html = form(protocol, turn, action="/send", instructions={...})   # one <form> per available message
given = transaction(protocol, turn, posted_fields)                # convert posted form fields to a transaction
```

`tests/actors/test_form.py` has one test per rule, using the same rule numbers.

| Rule | Guarantee |
|---|---|
| ACTOR-1 | `validate_turn` checks a turn before it is read: its four keys, its protocol hash, and its role. |
| ACTOR-2 | `form` renders one `<form>` per message the role can send. Each form displays the message's keys and read-only `in` values as non-input elements, renders one input per `supply` parameter, and puts the message name and keys in hidden fields. Output is plain HTML with no inline scripts or styles. |
| ACTOR-3 | Each input element matches its parameter type as listed in the table below. Its `title` attribute states the type concisely (via `describe_schema`). |
| ACTOR-4 | `transaction` converts each posted field to a JSON value according to its parameter type. An unchecked non-nullable Boolean checkbox yields `false`. An empty input for a nullable parameter yields `null`. |
| ACTOR-5 | Input that cannot be parsed as its parameter type is passed through as the raw submitted string. The engine then rejects the transaction as `malformed` and identifies each invalid field. |
| ACTOR-6 | The transaction's message name and keys come from the turn's matching template, not directly from the form post: a submission that matches no available message and key set in the turn raises `ValueError`. A submission cannot add undeclared parameters or alter `in` values. All rendered HTML text is escaped. |

| Parameter type | HTML input |
|---|---|
| `String` | Text input (`type="text"`), not required because a `String` may be empty. |
| `Integer`, `Float` | Number input (`type="number"`, `step="1"` for integers and `step="any"` for floats). |
| `Boolean` | Checkbox (`type="checkbox"`). |
| `Date` | Date input (`type="date"`). |
| Enumeration | `<select>` dropdown of its allowed values. |
| `Decimal`, `DateTime`, `Duration`, `URI`, `UUID`, `Bytes`, or reference | Required text input (`type="text" required`). |
| List, struct, or `JSON` | `<textarea>` accepting JSON text. |
| Nullable parameter | Same input without `required`; a nullable `Boolean` renders as a `<select>` with empty (`null`), `true`, and `false` options. |

Input selection is driven by the JSON Schema that flint-lang publishes for each message (`flint.adapters.schemas`), not by inspecting the protocol AST directly.

### Example

`examples/returns-desk/counter.py` serves the returns desk with one human-driven role rendered as HTML forms and the remaining roles implemented as functions:

```bash
python examples/returns-desk/counter.py desk.sqlite --role support --port 8765
```

`tests/actors/test_counter.py` exercises it over HTTP: it fetches the page, parses the rendered forms like a browser, posts a submission, and verifies that the message is appended to the log. A human approves a return and issues a refund while the customer, carrier, and payment roles advance in between. An invalid amount returns the engine's rejection on the page without writing to the log.

### Design choices

| Choice | Rationale and trade-off |
|---|---|
| Plain HTML with no scripts, styles, or browser validation beyond `required`. | The engine is the single validator and reports exact field locations on failure. Trade-off: invalid values are caught only after submission. |
| An empty nullable `String` input parses as `null`. | A single text input cannot distinguish `""` from `null`. Trade-off: a human cannot submit an empty string for a nullable `String` field. |
| Unparseable input is forwarded verbatim rather than rejected in `transaction`. | Keeps validation logic in one place: the engine. |
| The example server has no authentication. | It is a standalone example; role authorization is tracked as open point 6 in [founding.md](founding.md). |

### Known limits

- **Lists, structs, and `JSON` values are entered as raw JSON text.** Structs are not expanded into per-field inputs.
- **`DateTime` values are entered as text** in flint-lang's format, because the browser `<input type="datetime-local">` control omits time zones.
- **No manual browser inspection.** Tests verify the rendered HTML using an HTML parser.

## The agent harness

The agent harness is built on Pydantic AI (`>=2.77`) with an async-first, object-oriented design and externalized prompt templates. Unlike the minimal-dependency `flint-lang` engine, Tinderbox delegates model provider integration, tool loops, and usage tracking to Pydantic AI, keeps prompts overridable without editing source, and treats async coroutines as first-class (since synchronous functions can be called from coroutines, whereas the reverse is harder).

```python
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.usage import UsageLimits

from tinderbox.actors import PERMANENT, TRANSIENT, AgentActor, Prompts
from tinderbox.host import Dispatcher, RetryPolicy

model = OpenAIChatModel("the-model", provider=OpenAIProvider(base_url="http://host:8000/v1"))
support = AgentActor(
    protocol,
    model,
    brief="...",
    instructions={...},
    tools=[order, policy],
    prompts=Prompts(directory="deploy/prompts"),
    limits=UsageLimits(request_limit=8),
    attempts=3,
)
transaction = await support(turn)
Dispatcher(
    host,
    log,
    [(protocol, "support", support)],
    policy=RetryPolicy(transient=TRANSIENT, permanent=PERMANENT),
    escalate=tell,
)
```

From the outside, `support` is a standard async actor: it accepts a `Turn` and returns a `Transaction`.

| Owner | Responsibility |
|---|---|
| Pydantic AI | Request/tool-call loop, tool argument schemas, retries, `UsageLimits`, model/provider clients, and `FunctionModel` for tests. |
| Tinderbox (`AgentActor`) | Rendering the turn as prompts, deriving decision schemas from flint-lang, validating answers with the engine, and closing tools during the decision stage. |
| Deployment | Prompt overrides (`Prompts`), tools and toolsets, usage limits, and model configuration. |

Each turn executes two sequential Pydantic AI agent runs:

| Stage | Agent configuration | Termination |
|---|---|---|
| Work | `Agent(output_type=str)` with the turn's active toolsets and the deployment's `UsageLimits`. | Ends when the model responds without a tool call or hits a usage limit. If a limit interrupts after at least one complete model response, the actor proceeds to Decide using the history gathered so far; if stopped before any response, `UsageLimitExceeded` propagates. |
| Decide | A per-turn agent built over the Work conversation history with `NativeOutput` over one schema per available message, `tool_choice="none"`, the same tools wrapped in `ClosedToolset`, and `validate_decision` registered as its output validator. | Ends when the model produces an available message accepted by the engine. On rejection, the model receives the reason and retries up to `attempts` total tries before raising `NoMessageError`. |

No output schema allows sending nothing: every valid decision selects one of the turn's available messages.

### Classes and hooks

| Symbol | Role | Customization |
|---|---|---|
| `ModelActor` | Shared base class for `AgentActor` and `DecisionActor`; builds `TurnContext` in `context(turn)`. | Subclass and override `context`. |
| `AgentActor` | LLM-backed actor. `__call__(turn)` validates the turn (`validate_turn`), builds context (`context`), and runs `work` then `decide`. `resolve_toolsets()` combines `tools` with static or callable `toolsets`. `work` runs the worker agent via `run_step` and trims trailing unanswered tool calls with `trim_incomplete_messages`. `decide` constructs the decision agent with `build_decision_agent`, which uses `build_output_spec` and `validate_decision`. `run_step` iterates `agent.iter` node by node and forwards events via `notify_observer`. | Subclass and override any step hook (`context`, `resolve_toolsets`, `work`, `trim_incomplete_messages`, `decide`, `build_decision_agent`, `build_output_spec`, `validate_decision`, `run_step`, `notify_observer`). |
| `Prompts` | Jinja2 template renderer with one method per template name. | Pass `templates=`, `directory=`, or subclass `Prompts`. |
| `TurnContext` | Read-only dataclass passed as Pydantic AI `deps` so prompts and `RunContext`-aware tools can inspect the active turn, protocol, offers, and toolsets. | — |
| `Offer`, `Supply` | Prompt-facing representations of an available message template and each outgoing parameter it requires. | — |
| `ClosedToolset` | `WrapperToolset` used during Decide: keeps tool schemas visible so prior tool-call history stays valid, while raising `ModelRetry` with the `closed` prompt on any tool call. | — |
| `NoMessageError` | Raised when the model exhausts all decision attempts or triggers `UnexpectedModelBehavior`. | — |
| `capabilities=` | Sequence of Pydantic AI `AbstractCapability` hooks applied to both runs of a turn to intercept model requests or tool calls. The runtime plugin passes a capability that emits Firebox kernel events ([runtime.md](runtime.md), RUNTIME-13). | Pass any Pydantic AI capability. |
| `Observe`, `AgUi`, `REFUSED` | Real-time AG-UI observation. `Observe` is a sync or async callback `(turn, event_json)`. `AgUi` converts run steps and messages into AG-UI events via dedicated methods: `step_started`, `step_finished`, `request_events`, `response_events`, `text_events`, `reasoning_events`, `tool_call_events`, `tool_result_event`, `rejection_event` (emitting custom event `REFUSED = "refused"`), and `identifier` ([trajectory.md](trajectory.md)). | Pass `observe=`, and customize event translation via `events=` or a subclass of `AgUi`. |

Tools may be plain functions or any Pydantic AI `Tool` or `AbstractToolset`. **Tools are expected to be read-only with respect to protocol and knowledge-base state.** The harness cannot enforce this at runtime.

`tinderbox.tools.KnowledgeTools` provides a read-only toolset over `KnowledgeService`, evaluated through the active turn's role scopes ([tools.md](tools.md)). It lives in a separate package so `tinderbox.actors` does not depend on the knowledge base.

### Prompts

Default prompt templates live in `src/tinderbox/actors/templates/`. Deployments can override any template without editing Tinderbox source:

```python
Prompts(templates={"decide": "Entscheide. ..."})   # inline template override
Prompts(directory="deploy/prompts")                 # directory override; missing files fall back to defaults
class CustomPrompts(Prompts): ...                   # method override
```

| Template | When it is rendered |
|---|---|
| `instructions` | System instructions sent on every request: role, brief, and two-stage turn rules. |
| `turn` | Initial user context: the role's record and every available message offer. |
| `work` | Appended after `turn` to start the Work stage. |
| `decide` | Sent to request the constrained decision. |
| `closed` | Returned as `ModelRetry` feedback if the model calls a tool during Decide. |
| `refused` | Returned as `ModelRetry` feedback when `validate_decision` rejects an answer; receives `why`. |

Templates have access to `role`, `protocol`, `brief`, `record`, `tools` (Boolean indicating whether any tools are active), and `offers` (each `Offer` exposes `label`, `message`, `instruction`, `copy`, `reads`, and `supplies`, where each `Supply` exposes `name` and `kind`). The `json` filter serializes values as canonical JSON. `Prompts` uses Jinja's `StrictUndefined`, so referencing an unknown variable raises an error rather than rendering an empty string.

**Three strings come from Pydantic AI rather than Tinderbox templates:** the retry wrapper frame ("Your previous response failed the application's validation …"), the message for invalid JSON output, and any inline schema prompt injected for models whose profile requires it.

### Rules

`tests/actors/test_agent.py` has one test per rule, using the same rule numbers. No test contacts a real model endpoint; tests use Pydantic AI's `FunctionModel`.

| Rule | Guarantee |
|---|---|
| AGENT-1 | Given a turn, `AgentActor` returns a transaction matching one of the turn's messages and accepted by the engine against the turn's record. |
| AGENT-2 | The first request includes the role, brief, record, and every available message with its instruction, fixed `copy` fields, `reads`, and each `supply` parameter's type description. Identical turns produce identical requests. |
| AGENT-3 | Tools are open during Work. Tool calls return their results to the model, and Work ends when the model responds without a tool call. |
| AGENT-4 | `UsageLimits` bound Work, after which the model decides on the history gathered so far. `trim_incomplete_messages` drops any trailing model response whose tool calls were cut off by a limit before Decide runs. If a limit stops Work before the model has produced any complete response, `UsageLimitExceeded` is raised and the turn fails. When `request_limit == 0`, Work is skipped and the model decides in a single request. |
| AGENT-5 | Decide constrains output to one flint-lang schema per available message, retains the same tool declarations with `tool_choice="none"`, and offers no option to send nothing. |
| AGENT-6 | Any tool call attempted during Decide does not execute; `ClosedToolset` responds with the `closed` prompt. |
| AGENT-7 | Output that is not valid JSON, does not match an available message of the turn, or is rejected by the engine triggers a retry with the rejection reason. Exhausting `attempts` raises `NoMessageError`. |
| AGENT-8 | Deployments can override prompts via inline strings (`templates=`), a directory (`directory=`), or subclass methods without modifying source. Unknown template names, missing directories, and undefined template variables raise errors. |
| AGENT-9 | A role with no active tools sends no tool declarations in its requests, and its prompts omit tool instructions. |
| AGENT-10 | Subclasses can override individual steps. Invalid turn payloads raise `ValueError` via `validate_turn`. |
| AGENT-11 | Over the wire to an OpenAI chat-completions endpoint, the Decide request carries the same `tools` list as Work, `tool_choice="none"`, and the output schema in `response_format`. |
| AGENT-12 | The returns-desk protocol runs to completion with `AgentActor` driving the `support` role. |
| AGENT-13 | A turn that raises `NoMessageError` is retried according to the dispatcher's `RetryPolicy`, and parked once attempts are exhausted ([host.md](host.md), "A turn that failed"). |
| AGENT-14 | Model-actor exceptions are partitioned into `TRANSIENT` and `PERMANENT`. A rejected endpoint request is permanent: over the wire, an HTTP 401 parks the turn on the first attempt. |
| AGENT-15 | An `observe` callback receives AG-UI events in order for every step, system instruction, model request, tool call (arguments and result), model text/reasoning output, and rejected decision with its feedback. Every started step emits a matching step-finished event regardless of how it terminates. Omitting `observe` leaves turn behavior unchanged. Async `observe` callbacks are awaited before the next model request. |

Over the wire, Pydantic AI formats a multi-message `NativeOutput` union as `{"result": {"kind": "Approve", "data": {...}}}`, where `data` conforms to flint-lang's transaction schema. When only one message is available in the turn, Pydantic AI does not add the `result` wrapper and expects the transaction object directly: `{"protocol": "sha256:...", "message": "Patch1", "keys": {...}, "out": {...}}`. Real model endpoints follow the schema automatically; test `FunctionModel` stubs can inspect `output_object` on the request parameters to see which form is requested.

### Error classification and turn failures

`AgentActor` and `DecisionActor` raise exceptions, and the dispatcher's `RetryPolicy` decides whether to retry or park the turn ([host.md](host.md), "A turn that failed"). `tinderbox.actors` exports two exception tuples for this purpose:

| Exception | Classification | Rationale |
|---|---|---|
| `NoMessageError`: the model failed to produce an accepted message | `TRANSIENT` | LLM outputs are non-deterministic and vary across attempts. |
| `UsageLimitExceeded`: a usage limit halted Work before any model response | `TRANSIENT` | Non-determinism: identical prompts and settings can trip a limit in one run and succeed in the next. |
| `ModelAPIError` (and transient subclasses: unreachable endpoint, timeout, 5xx, overload, rate limit) | `TRANSIENT` | Endpoint availability typically recovers on retry. |
| `ModelRequestRejectedError` (and subclasses: invalid API key, unknown model, context length, schema error) | `PERMANENT` | The request will keep failing until configuration changes. |
| `ModelQuotaExceededError` | `PERMANENT` | Retrying does not restore an exhausted quota. |
| `UndecidedError` (and its subclass `LowConfidenceError`): invalid decision-model answer, engine rejection, or confidence below threshold | `PERMANENT` | Decision models do not sample; given the same state they return the same answer, so the turn is parked for human intervention. |
| Any other exception | Unclassified | Treated as a program bug; terminates the dispatcher run (or faults the actor's plugin). |

Because `ModelRequestRejectedError` and `ModelQuotaExceededError` subclass `ModelAPIError`, `RetryPolicy` evaluates `permanent` before `transient`. Beneath the dispatcher's retry policy, the underlying HTTP client may perform two transport-level retries within a single dispatch attempt.

Manual verification (2026-12-02): an unreachable endpoint was attempted three times (with 0.5 s and 1 s backoff) and then parked as `exhausted`; a missing endpoint path (HTTP 404) parked immediately on the first attempt as `permanent`.

### Example and manual model run

`examples/returns-desk/agent_desk.py` runs an LLM at the `support` role with two read-only tools: order lookup and shop policy lookup.

```bash
python examples/returns-desk/agent_desk.py desk.sqlite --url http://host:8000/v1 --model the-model --returns 4 --show
```

A manual smoke test (no automated test contacts a live endpoint) ran four returns against `qwen3.8-flash-next-unsloth-ud-q5_k_xl` on `llama.cpp`:

| Metric | Result |
|---|---|
| Completed returns | 4 of 4 |
| `support` turns | 7: three `Approve`, one `Reject` (worn item, `settlement="none"`), two `Refund`, one `Escalate` (order of 249.00) |
| Failed turns | 0 |
| Tool calls | 16 |
| Elapsed time | 134 seconds |

Three observations from manual runs:

- **Excessive parallel tool calls:** one model reply issued roughly seventy calls to the two tools at once. Setting `parallel_tool_calls=False` in Pydantic AI `ModelSettings` eliminated the issue; the example enables this setting.
- **Premature decision after a tool-call limit:** with `tool_calls_limit=12`, the seventy-call reply was truncated and dropped, leaving the model with no order data and causing it to refund `0.00` (a valid `Decimal`). `AgentActor` now raises `UsageLimitExceeded` if Work produces no complete model response, and the example omits a tool-call limit unless explicitly passed.
- **Unconstrained `String` fields:** in an early manual run, `Reject.settlement` contained a fabricated sentence describing an exchange window because the charter declared `String`. Values restricted to a fixed set should be modeled as charter enumerations.

### Design choices

| Choice | Rationale and trade-off |
|---|---|
| Two separate agent runs instead of mutating one run mid-flight. | Pydantic AI does not allow overriding `output_type` per run on an agent that has an output validator, and the decision schema depends on the turn. `build_decision_agent` therefore constructs the decision agent per turn. |
| Tools are blocked by `ClosedToolset` in addition to `tool_choice="none"`. | Testing showed Pydantic AI still executes a tool if the model emits a tool call despite `tool_choice="none"`. `ClosedToolset` guarantees no tool runs during Decide. |
| Jinja2 for templates instead of Pydantic AI's built-in Handlebars strings. | Turns contain lists of offers and supplies, and Jinja2 is familiar to Python developers. Trade-off: an extra dependency. |
| The engine is the sole validator of candidate transactions; Pydantic AI does not run secondary schema validation. | Keeps rejection diagnostics in one place with exact field locations; endpoints enforcing `response_format` already validate the schema. |
| No output option sends nothing. | The two-stage loop exists to prevent the model from returning a prose response that fails to advance the protocol. Trade-off: if a role should be able to defer action, the protocol author must model an explicit message for it. |
| `limits` uses Pydantic AI's `UsageLimits` rather than a custom step counter. | Bounds requests, tool calls, and tokens with a standard type. |
| `UnexpectedModelBehavior` is wrapped as `NoMessageError`. | Provides a single exception type for all model-side decision failures. |
| Actors raise exceptions and export `TRANSIENT`/`PERMANENT` instead of importing the host. | Keeps `tinderbox.actors` decoupled from `tinderbox.host`. Deployments pass the lists to `RetryPolicy`; unclassified exceptions propagate as program faults (ending `run`, or failing the actor's plugin under Firebox; see [runtime.md](runtime.md), ROLE-13). |

### Known limits

- **Retried failures are not logged.** Only parked turns are written to the log ([host.md](host.md), "The entry of a turn").
- **A request limit hit after a single tool call still proceeds to Decide.** Only a Work run with zero complete model responses raises `UsageLimitExceeded`.
- **Model identity, token counts, and cost are not recorded in the log envelope.** Pydantic AI exposes usage data, but a receipt format has not yet been designed.
- **Pydantic AI prints a one-time startup banner** mentioning its hosted service. Set `PYDANTIC_AI_NO_BANNER=1` to suppress it.
- **Pydantic AI releases frequently:** built on 2.77; `pyproject.toml` requires `>=2.77`.
- **`counter.py` uses a synchronous HTTP server** and creates an event loop per dispatcher call, which is sufficient for function actors.
- **The harness bundles no built-in tools.** Callers pass custom tools or attach `tinderbox.tools.KnowledgeTools` ([tools.md](tools.md)).

For discrete-choice roles backed by a decision model, use `DecisionActor` below.

## The decision actor

Drives discrete-choice roles with a Pydantic AI `DecisionModel`, using the `flint-platform` ontology shape to describe enumeration options.

```python
from pydantic_ai.models.system_one import SystemOneModel
from pydantic_ai.providers.system_one import SystemOneProvider

from tinderbox.actors import DecisionActor

model = SystemOneModel("the-model", provider=SystemOneProvider(base_url="http://host:8001/v1"))
triage = DecisionActor(
    protocol,
    model,
    "triage",
    brief="...",
    instructions={...},
    ontology=ontology,
    threshold=0.6,
)
transaction = await triage(turn)
```

A decision model generates no free-form text. Instead, it receives a state description and typed questions and returns probability distributions over each question's options. `DecisionActor` makes a single `model.decide` request per turn:

| Question | Key | Kind |
|---|---|---|
| Which message to send (when more than one offer is available) | `message` (`MESSAGE`) | `ChoiceQuestion` over offer labels, each described by its deployment instruction. |
| Enumeration or nullable `Boolean` outgoing parameter | `<offer>.<value>` | `ChoiceQuestion` over allowed values, described by the ontology (nullable parameters include an option for `null`). |
| Non-nullable `Boolean` outgoing parameter (`is_required_boolean`) | `<offer>.<value>` | `NoulQuestion` (yes/no); evaluates to `true` when its probability is `>= 0.5`. |

`DecisionActor` builds the transaction for the selected message using only the answers for that message, ignores answers for unselected messages, and validates the transaction with `Engine.decide` before returning it. No answer sends nothing.

**Subclass hooks and helpers:** `DecisionActor` exposes `build_questions(context)`, `build_question(context, offer, supply)`, `parse_answers(context, questions, answers)`, and `select_answer(context, name, questions, answers)` as overridable methods. `tinderbox.actors.decision` also provides `is_required_boolean(schema)` and `options(schema)`.

**Discrete-choice restriction:** a decision model cannot drive a role whose outgoing messages supply non-discrete types (`String`, `Decimal`, minted keys, and so on). `DecisionActor.__init__` validates every `OUT` parameter of `role` at construction time and raises `ValueError` listing every unsupported parameter.

### Ontology

Option descriptions come from a platform-shaped ontology (`docs/ontology-shape.md` in `flint-platform`), where `enumerations` maps each enumeration name to a list of `{"value", "description"}` objects:

```json
{"enumerations": {"Queue": [{"value": "billing", "description": "Invoices, charges, payments and refunds."},
                            {"value": "technical", "description": "The product does not work as it should."},
                            {"value": "account", "description": "Signing in, passwords, and changes to an account."}]}}
```

The charter defines the allowed values and the ontology defines their descriptions. An ontology enumeration matches a protocol parameter when it has **the exact same set of non-null values**. When an ontology is provided, every enumeration parameter of the role must match exactly one ontology enumeration; zero or multiple matches raise `ValueError` at construction time. When `ontology` is omitted, options have no descriptions.

### Decision-model prompts

Three additional templates live in `src/tinderbox/actors/templates/` and support the same three override mechanisms (`templates=`, `directory=`, or subclassing `Prompts`):

| Template | Purpose |
|---|---|
| `state` | State summary evaluated by the decision model: role, brief, and role record. |
| `choose` | Instructions for the `message` selection question. |
| `value` | Instructions for a single parameter question; receives `offer` and `supply`, where `supply.instruction` resolves `instructions["Message.value"]` first and falls back to `instructions["value"]`. |

### Rules

`tests/actors/test_decision.py` has one test per rule, using the same rule numbers. No test contacts a real model endpoint; tests use a Pydantic AI `DecisionModel` backed by an in-memory stub.

| Rule | Guarantee |
|---|---|
| DEC-1 | Given a turn, `DecisionActor` sends a single decision request and returns a transaction for the selected message and its chosen values that the engine accepts. |
| DEC-2 | The request carries the rendered `state`, a `message` question (when multiple offers exist), and one question per outgoing parameter of each offer. Enumerations become `ChoiceQuestion` instances with ontology descriptions; non-nullable `Boolean` parameters become `NoulQuestion` instances. Parameter instructions resolve `Message.value` before `value`. |
| DEC-3 | When only one message is available, no `message` question is asked. Nullable parameters include a `null` option. |
| DEC-4 | Only answers belonging to the selected message are read and checked. |
| DEC-5 | When `threshold` is set, any selected answer whose probability is below `threshold` raises `LowConfidenceError` carrying the question name and full probability distribution (for yes/no questions, the probability of the chosen `true` or `false` outcome is checked). |
| DEC-6 | Constructing `DecisionActor` for a role with any outgoing parameter a decision model cannot choose raises `ValueError` naming every unsupported parameter. |
| DEC-7 | An ontology enumeration matches a parameter iff it has the exact same non-null values. Zero matches, multiple matches, or a malformed ontology raises `ValueError` at construction time. |
| DEC-8 | Deployments customize state and question text via `Prompts` without editing source. Actor `settings` are merged over the model's defaults on each request. |
| DEC-9 | A missing or mismatched answer, or a choice rejected by the engine, raises `UndecidedError`. |
| DEC-10 | Over the wire to a `/v1/systemone` endpoint, the request contains the state and typed questions, and the response yields a transaction. A rejected endpoint request is classified as permanent. |
| DEC-11 | Tickets are routed end-to-end by `Dispatcher`, and a low-confidence turn (`LowConfidenceError`) is parked on the first attempt. |
| DEC-12 | When `confidence` names a `Float`, `Decimal`, or `String` `OUT` parameter on the role's outgoing messages, `DecisionActor` omits it from the model's questions and populates it directly with the minimum calibrated probability across every selected answer of the turn so downstream policy roles can band confidence in-band. |

### Example and manual model run

`examples/triage/` contains a charter whose `triage` role supplies only enumerations and a Boolean, a matching ontology, and `triage.py`, which routes five sample tickets:

```bash
python examples/triage/triage.py tickets.sqlite --url http://host:8001/v1 --model the-model --threshold 0.6
```

A manual smoke test (no automated test contacts a live endpoint) ran `vllm-d3-Q4_K_M` behind `llama.cpp`:

| Ticket | Message sent (no threshold) |
|---|---|
| Charged twice, asks for a refund | `Route`: billing, calm, urgent |
| The export crashes and the VAT return is due today | `Route`: technical, upset, urgent |
| A free cruise | `Close`: spam, calm |
| A password reset that never arrives | `Route`: account, calm, urgent |
| A leaking washing machine | `Close`: unrelated, calm |

All five turns completed in 4 seconds. With `--threshold 0.9`, two tickets were routed and three were parked—each due to a single parameter (`urgent` at 0.73 and 0.54, and the spam ticket's `tone` at 0.77). This was a single five-ticket smoke test, not a benchmark.

### Design choices

| Choice | Rationale and trade-off |
|---|---|
| Calls `DecisionModel.decide` directly instead of wrapping it in a Pydantic AI `Agent`. | Pydantic AI's agent wrapper rejected transaction schemas containing constants and keys and auto-generated question wording. `decide` is the public single-request API and keeps all prompt text in Tinderbox templates. Because decision models have no tools, loops, or retries, an agent wrapper adds no value. |
| One request per turn asks for all offers' parameters alongside `message`. | Completes in a single model forward pass. Trade-off: answers for unselected messages are discarded. |
| Matches ontology enumerations by exact value set rather than by name. | Flint charter enumerations are anonymous. Trade-off: an ontology cannot contain two distinct enumerations with identical value sets for the same role. |
| Confidence `threshold` is optional and disabled by default. | Uses the calibrated probabilities that decision models provide and LLMs lack. Trade-off: a single threshold applies to every question. |
| Threshold checks the model's probability for the chosen option directly. | Clear semantics; the answer object's separate `confidence` field is ignored. |
| `UndecidedError` (including `LowConfidenceError`) is classified as `PERMANENT`. | Decision models are deterministic for a given state, so retrying without human intervention produces the same result. A deployment using a stochastic decision model can move the class to `TRANSIENT`. |
| `DecisionActor` takes `role` at construction time. | Fails fast if the role supplies non-discrete parameters. `AgentActor` does not need this check. |
| `ModelActor` serves as the shared base class for both actors. | Both actors build identical `TurnContext` objects for prompt rendering. |

### Known limits

- **Enumerations and Booleans only.** Scalar score questions supported by decision models are unused because Flint charters have no bounded-score type.
- **No mixed value sourcing.** A decision model cannot drive a role that also needs a generated label or timestamp, even if a helper function could supply it.
- **Per-question probabilities are not persisted separately.** Setting `confidence="<param>"` carries the turn's minimum calibrated probability (`min(probs)`) in-band on the outgoing message (`Float`, `Decimal`, or `String`), while full per-option distributions remain available in `LowConfidenceError` (and parked log entries) when `threshold` is set.
- **Single threshold per actor** rather than per-question thresholds.

## Architectural rationale

The actor layer separates the uniform execution seam from the model-specific execution loop:

| Component | Requirement |
|---|---|
| Seam | A function-like actor interface: `Turn` in, `Transaction` out. |
| Provider plugins | Built-in model integrations; OpenAI-compatible chat completions (vLLM, SGLang, `llama.cpp`, etc.) is the standard baseline. |
| Agent loop | Owned by Tinderbox in two stages (Work and Decide) with constrained decoding. |
| Logic roles | Supported via `/v1/systemone` decision models or a Rete engine. |

**Two-stage execution in `flint-platform`** (records 0036 and 0056; informative background, not binding on Tinderbox):

1. **Work:** the agent reads context, calls tools, and reasons in free text. Its prompt lists the available messages and their outgoing parameters.
2. **Decide:** the agent takes one final turn over the accumulated conversation with the same prompt and tool list, but tools are disabled and output is constrained to one of the available message schemas. Any tool call fails decoding and never executes.

A step budget bounds the first stage; once reached, the second stage runs on the gathered context.

**Encapsulated `Turn -> Transaction` contract.** From the outside, `AgentActor` remains a single function returning a filled message template—not a stream of fragments or tool calls—with the two-stage Work/Decide loop encapsulated inside it. Only LLM-driven roles use this two-stage process, to remove the model's freedom to return a prose response that fails to move the protocol forward: proving protocol liveness has little force if a non-deterministic model can ignore prompt instructions. Combined with read-only tools, this guarantees that system state cannot be mutated as a side effect of tool calls, so every state change flows through the log.

**Decision models and ontologies.** A `/v1/systemone` decision model answers typed questions (`choice`, `score`, or yes/no) about a state and returns a probability per answer; it generates no free-form text and invokes no tools. Because it has no text generation and no rule representation from which to derive knowledge-base queries, its outgoing parameters must be enumerations or Booleans, with option descriptions supplied via the `flint-platform` ontology shape (`enumerations` with per-value descriptions, `docs/ontology-shape.md`).

**Event-driven dispatch and behavioral throttling.** Dispatch is event-driven from the log rather than polled in a loop (`Dispatcher` replaced the earlier polling `hop` and `run` helpers; see [host.md](host.md), "Log-driven dispatch"). Each log entry updates affected role records; any role with an enabled message is dispatched, and its resulting transaction is appended to the log. Restricting dispatch to *newly* enabled templates—to stop an always-enabled message from looping indefinitely—was rejected because baking behavioral constraints not expressed in the protocol language into the dispatcher would alter protocol semantics (for example, breaking protocols that intentionally ping continuously). Preventing unbounded self-loops belongs to protocol modeling; the dispatcher may delay turns, and rate or cost limits are explicit operator controls reported as data.
