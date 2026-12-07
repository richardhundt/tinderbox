"""The agent harness (``docs/actors.md``, AGENT-1 to AGENT-15).

No test reaches a model.  ``Script`` is Pydantic AI's ``FunctionModel``: a
model that answers each request with the next reply of the test.  One test
goes over HTTP, to a server on this machine that the test started.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable, Iterator
from contextlib import aclosing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import jsonschema
import pytest
from charter.adapters.schemas import Schemas
from charter.engine import Engine
from charter.model.protocol import Protocol
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.exceptions import (
    ModelAuthenticationError,
    ModelConnectionError,
    ModelContextWindowExceededError,
    ModelNotFoundError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelServerError,
    ModelTimeoutError,
    UsageLimitExceeded,
)
from pydantic_ai.messages import ModelMessage, ModelResponse, RetryPromptPart, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.usage import UsageLimits

from tinderbox.actors import PERMANENT, TRANSIENT, AgentActor, AgUi, NoMessageError, Prompts, TurnContext
from tinderbox.host import Dispatcher, Host, RetryPolicy
from tinderbox.log import SqliteLog

ROLES = ("customer", "support", "carrier", "payments", "finance")
INSTRUCTIONS = {"Approve": "Approve a return of an unworn item.", "Reject": "Reject a return of a worn item."}
ORDERS = {"O-1": {"orderId": "O-1", "item": "Trail Runner shoes, size 44", "price": "89.90", "bought": "2026-10-20"}}
APPROVE = {"decision": "approved", "label": "DHL-RET-R-1"}

Reply = ModelResponse | Callable[[AgentInfo], ModelResponse]


class Script:
    """A model that answers with the replies of a test, in order.  It
    keeps what each request had: the conversation, and what Pydantic AI
    says of the request."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.requests: list[tuple[list[ModelMessage], AgentInfo]] = []
        self.model = FunctionModel(self._answer)

    def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        self.requests.append((list(messages), info))
        reply = self.replies.pop(0)
        return reply(info) if callable(reply) else reply

    def last_said(self, number: int) -> str:
        """The text of the last part of request *number*: what the user,
        a tool or a retry said last."""
        return str(self.requests[number][0][-1].parts[-1].content)  # type: ignore[union-attr]


def says(text: str) -> ModelResponse:
    return ModelResponse(parts=[TextPart(text)])


def reads(*names: str, tool: str = "order") -> ModelResponse:
    """A reply that calls a tool, once for each order."""
    return ModelResponse(parts=[ToolCallPart(tool, {"order_id": name}, tool_call_id=f"call-{number}") for number, name in enumerate(names, start=1)])


def alternatives(info: AgentInfo) -> dict[str, dict[str, Any]]:
    """For each message that a decision offers, the schema of its
    transaction: what charter published, inside Pydantic AI's union."""
    held = info.model_request_parameters.output_object
    assert held is not None
    return {one["properties"]["kind"]["const"]: one["properties"]["data"] for one in held.json_schema["properties"]["result"]["anyOf"]}


def sends(message: str, out: dict[str, Any]) -> Callable[[AgentInfo], ModelResponse]:
    """A reply to a decision: *message*, with its constants copied from the
    schema of the request and *out* supplied."""

    def reply(info: AgentInfo) -> ModelResponse:
        properties = alternatives(info)[message]["properties"]
        keys = {name: schema["const"] for name, schema in properties["keys"]["properties"].items()}
        data = {"protocol": properties["protocol"]["const"], "message": message, "keys": keys, "out": out}
        return says(json.dumps({"result": {"kind": message, "data": data}}))

    return reply


def support_turn(refund: Protocol) -> Any:
    """The turn of support after the customer opened a return: it can
    approve or reject.  A turn is data; no host is needed to make one."""
    engine = Engine(refund)
    blank = engine.initial_record({})
    values = {"returnId": "R-1", "orderId": "O-1", "item": "Trail Runner shoes, size 44", "reason": "A full size too small"}
    opened = engine.step(blank, Engine.fill(engine.enabled(blank, "customer")[0], values))
    record = engine.apply(blank, engine.receive(blank, engine.sent_message(opened["outcome"])))
    return {"protocol": refund.content_hash, "role": "support", "templates": engine.enabled(record, "support"), "record": record}


class Orders:
    """A tool that reads an order, and keeps what it was asked."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def order(self, order_id: str) -> dict[str, str]:
        """Read an order of the shop."""
        self.asked.append(order_id)
        return ORDERS.get(order_id, {"error": "there is no such order"})


def shape(messages: list[ModelMessage]) -> list[str]:
    """A conversation in short: the kind of each part, in order."""
    names: dict[type, str] = {UserPromptPart: "user", ToolReturnPart: "tool", RetryPromptPart: "retry", TextPart: "text", ToolCallPart: "call"}
    return [names.get(type(part), type(part).__name__) for message in messages for part in message.parts]


async def test_agent_1_a_turn_in_and_a_transaction_out_that_the_engine_accepts(refund: Protocol) -> None:
    turn = support_turn(refund)
    script = Script(says("The item is unworn. I approve."), sends("Approve", APPROVE))
    given = await AgentActor(refund, script.model)(turn)
    assert given == {"protocol": refund.content_hash, "message": "Approve", "keys": {"returnId": "R-1"}, "out": APPROVE}
    assert Engine(refund).decide(turn["record"], given)["outcome"] == "accepted"
    assert len(script.requests) == 2 and script.replies == []


async def test_agent_2_the_first_request_has_the_role_the_record_and_each_message_that_it_can_send(refund: Protocol) -> None:
    turn = support_turn(refund)
    firsts = []
    for _ in range(2):
        script = Script(says("Done."), sends("Approve", APPROVE))
        await AgentActor(refund, script.model, brief="You work at the returns desk of a shoe shop.", instructions=INSTRUCTIONS)(turn)
        firsts.append((script.requests[0][1].instructions, script.last_said(0)))
    # The same turn gives the same request.
    assert firsts[0] == firsts[1]
    system, user = firsts[0]
    assert system is not None and "'support'" in system and "'Refund'" in system
    assert "You work at the returns desk of a shoe shop." in system
    assert json.dumps(turn["record"], ensure_ascii=False, sort_keys=True) in user
    for template in turn["templates"]:
        copied = {"protocol": refund.content_hash, "message": template["message"], "keys": {"returnId": "R-1"}}
        assert "Copy: " + json.dumps(copied, sort_keys=True) in user
        assert INSTRUCTIONS[template["message"]] in user
    assert 'It reads: {"item": "Trail Runner shoes, size 44", "reason": "A full size too small"}' in user
    assert 'You supply, under "out": decision (String), label (String)\n' in user
    assert 'You supply, under "out": decision (String), rejection (String), settlement (String)\n' in user
    assert user.endswith("Work now. When you have what you need, say what you found, with no tool call.")


async def test_agent_3_while_it_works_the_model_reads_with_its_tools_until_it_answers_with_no_call(refund: Protocol) -> None:
    orders = Orders()
    script = Script(reads("O-1"), says("Bought on 20 October, unworn."), sends("Approve", APPROVE))
    await AgentActor(refund, script.model, tools=[orders.order])(support_turn(refund))
    (_, first), (second, _), (third, _) = script.requests
    assert [tool.name for tool in first.function_tools] == ["order"] and first.function_tools[0].description == "Read an order of the shop."
    assert first.allow_text_output and (first.model_settings or {}).get("tool_choice") is None
    # The call and what the tool read are in the conversation of the next request.
    assert shape(second) == ["user", "call", "tool"]
    returned = second[-1].parts[0]
    assert isinstance(returned, ToolReturnPart) and returned.content == ORDERS["O-1"] and returned.tool_call_id == "call-1"
    assert shape(third) == ["user", "call", "tool", "text", "user"]
    assert orders.asked == ["O-1"]


async def test_agent_4_the_limits_bound_the_work_and_then_the_model_decides_on_what_it_has(refund: Protocol) -> None:
    turn = support_turn(refund)
    # A limit of two requests: each calls a tool that runs, and the third request is the decision.
    orders = Orders()
    script = Script(reads("O-1"), reads("O-1"), sends("Approve", APPROVE))
    await AgentActor(refund, script.model, tools=[orders.order], limits=UsageLimits(request_limit=2))(turn)
    assert [info.model_request_parameters.output_mode for _, info in script.requests] == ["text", "text", "native"]
    assert shape(script.requests[2][0]) == ["user", "call", "tool", "call", "tool", "user"] and len(orders.asked) == 2

    # A limit of tool calls: a reply with three calls is not run, and it is not in the conversation of the decision.
    orders = Orders()
    script = Script(reads("O-1"), reads("O-1", "O-1", "O-1"), sends("Approve", APPROVE))
    await AgentActor(refund, script.model, tools=[orders.order], limits=UsageLimits(tool_calls_limit=2))(turn)
    assert shape(script.requests[2][0]) == ["user", "call", "tool", "user"] and len(orders.asked) == 1

    # A limit that stops the model before it has read or said anything leaves nothing to decide on: the turn failed.
    orders = Orders()
    script = Script(reads("O-1", "O-1", "O-1"))
    with pytest.raises(UsageLimitExceeded):
        await AgentActor(refund, script.model, tools=[orders.order], limits=UsageLimits(tool_calls_limit=2))(turn)
    assert orders.asked == [] and len(script.requests) == 1

    # With no request for the work the model decides at once: one request, with the turn and the decision.
    script = Script(sends("Approve", APPROVE))
    await AgentActor(refund, script.model, tools=[orders.order], limits=UsageLimits(request_limit=0))(turn)
    ((only, info),) = script.requests
    assert shape(only) == ["user"] and info.model_request_parameters.output_mode == "native"
    assert script.last_said(0).startswith("The record of your role") and "\n\nNow decide. Your tools are closed." in script.last_said(0)


async def test_agent_5_the_decision_is_held_to_the_schema_of_the_messages_that_the_role_can_send_with_the_tools_closed(refund: Protocol) -> None:
    turn = support_turn(refund)
    script = Script(says("I approve."), sends("Approve", APPROVE))
    given = await AgentActor(refund, script.model, tools=[Orders().order])(turn)
    (_, work), (conversation, decision) = script.requests
    # The tools are in the request, as they were while the model worked, and they are closed.
    assert [tool.name for tool in decision.function_tools] == [tool.name for tool in work.function_tools] == ["order"]
    assert decision.model_settings is not None and decision.model_settings.get("tool_choice") == "none"
    assert shape(conversation) == ["user", "text", "user"] and script.last_said(1).startswith("Now decide. Your tools are closed.")
    assert decision.instructions == work.instructions
    # One alternative for each message, each the schema that charter publishes, and none that sends nothing.
    published = Schemas(refund).transaction(turn["templates"])["anyOf"]
    assert decision.model_request_parameters.output_mode == "native"
    assert alternatives(decision) == {"Approve": published[0], "Reject": published[1]}
    jsonschema.validate(given, published[0])


async def test_agent_6_a_call_of_a_tool_while_the_model_decides_does_not_run_and_the_model_is_told(refund: Protocol) -> None:
    orders = Orders()
    script = Script(says("I approve."), reads("O-1"), sends("Approve", APPROVE))
    given = await AgentActor(refund, script.model, tools=[orders.order])(support_turn(refund))
    assert given["message"] == "Approve" and orders.asked == []
    again, info = script.requests[2]
    # The call is answered as a tool is, with the ``closed`` prompt and not with what the tool reads.
    assert shape(again) == ["user", "text", "user", "call", "tool"]
    answered = again[-1].parts[-1]
    assert isinstance(answered, ToolReturnPart) and answered.outcome == "retried"
    assert answered.content == "Your tools are closed. Answer with your decision: one of the messages that you can send now."
    assert info.model_settings is not None and info.model_settings.get("tool_choice") == "none"


async def test_agent_7_an_answer_that_is_no_message_of_the_turn_is_told_why_and_asked_again_and_then_it_is_no_message(refund: Protocol) -> None:
    turn = support_turn(refund)
    other = {"protocol": refund.content_hash, "message": "Refund", "keys": {"returnId": "R-1"}, "out": {"amount": "89.90"}}
    script = Script(
        says("Work."),
        says("I approve the return."),
        says(json.dumps({"result": {"kind": "Approve", "data": other}})),
        sends("Approve", {"decision": 7, "label": "L"}),
    )
    with pytest.raises(NoMessageError, match="'support' gave no message that it can send") as raised:
        await AgentActor(refund, script.model, attempts=3)(turn)
    assert raised.value.role == "support"
    # Four requests: the work, and three times the decision.  Each later one says why the answer before it was not taken.
    assert len(script.requests) == 4
    assert "Invalid JSON" in script.last_said(2)
    assert 'That answer is not taken: no message that you can send now is "Refund" with the keys {"returnId": "R-1"}.' in script.last_said(3)

    # The engine is asked, and what it says goes to the model.  One wrong answer and then a right one is a transaction.
    script = Script(says("Work."), sends("Approve", {"decision": 7, "label": "L"}), sends("Approve", APPROVE))
    assert (await AgentActor(refund, script.model)(turn))["out"] == APPROVE
    refused = 'the engine does not accept it: {"outcome": "malformed", "problems": [{"at": ["out", "decision"], "problem": "wrong type"}]}'
    # Pydantic AI puts a frame of its own around what the model is told.
    assert f"That answer is not taken: {refused}. Answer again with one of the messages that you can send now." in script.last_said(2)


async def test_agent_8_a_deployment_changes_a_prompt_by_a_text_a_folder_or_a_method_and_edits_no_source(refund: Protocol, tmp_path: Path) -> None:
    turn = support_turn(refund)

    async def asked(prompts: Prompts) -> tuple[str | None, str, str]:
        script = Script(says("Work."), sends("Approve", APPROVE))
        await AgentActor(refund, script.model, brief="A shoe shop.", prompts=prompts)(turn)
        return script.requests[0][1].instructions, script.last_said(0), script.last_said(1)

    # The text of a template.
    system, work, decide = await asked(Prompts(templates={"instructions": "Du bist {{ role }} im Protokoll {{ protocol }}. {{ brief }}", "decide": "Entscheide."}))
    assert (system, decide) == ("Du bist support im Protokoll Refund. A shoe shop.", "Entscheide.")
    assert work.startswith("The record of your role")

    # A folder: a template that it has is used, and each other is Tinderbox's.
    (tmp_path / "work.jinja").write_text("Think about {{ offers | map(attribute='message') | join(' or ') }}.\n")
    system, work, decide = await asked(Prompts(directory=tmp_path))
    assert work.endswith("\n\nThink about Approve or Reject.") and decide.startswith("Now decide.")
    assert system is not None and system.startswith("You act as the role 'support'")

    # A method.
    class Short(Prompts):
        def turn(self, context: TurnContext) -> str:
            return "You can send: " + ", ".join(offer.message for offer in context.offers) + "."

    _, work, _ = await asked(Short())
    assert work.startswith("You can send: Approve, Reject.\n\nWork now.")

    # A template that is not one, a folder that is not there, and a name that a template cannot use: each is an error.
    with pytest.raises(ValueError, match="there is no template 'descide'"):
        Prompts(templates={"descide": "Decide."})
    with pytest.raises(ValueError, match="is not there"):
        Prompts(directory=tmp_path / "nowhere")
    with pytest.raises(Exception, match="'customer' is undefined"):
        await asked(Prompts(templates={"work": "Ask {{ customer }}."}))


async def test_agent_9_a_role_with_no_tools_has_none_in_its_requests(refund: Protocol) -> None:
    script = Script(says("I approve."), sends("Approve", APPROVE))
    await AgentActor(refund, script.model)(support_turn(refund))
    (_, work), (_, decision) = script.requests
    assert work.function_tools == [] and decision.function_tools == []
    assert work.instructions is not None and "tools" not in work.instructions
    assert script.last_said(1).startswith("Now decide. Answer with exactly one")


async def test_agent_10_a_subclass_changes_one_step(refund: Protocol) -> None:
    class Careful(AgentActor):
        """An actor of a shop that takes no return back without a label of its carrier."""

        def validate_decision(self, ctx: RunContext[TurnContext], given: dict[str, Any]) -> Any:
            taken = super().validate_decision(ctx, given)
            if taken["message"] == "Approve" and not taken["out"]["label"].startswith("DHL-"):
                raise ModelRetry("The label is not one of our carrier.")
            return taken

    script = Script(says("Work."), sends("Approve", {"decision": "approved", "label": "UPS-1"}), sends("Approve", APPROVE))
    assert (await Careful(refund, script.model)(support_turn(refund)))["out"] == APPROVE
    assert "The label is not one of our carrier." in script.last_said(2)

    with pytest.raises(ValueError, match="a turn: "):
        nobody: Any = {**support_turn(refund), "role": "nobody"}
        await AgentActor(refund, Script().model)(nobody)
    with pytest.raises(ValueError, match="once or more"):
        AgentActor(refund, Script().model, attempts=0)


class Endpoint:
    """An HTTP server on a free port of this machine that speaks chat
    completions: it keeps the body of each request and answers with the
    next message that the test gave it."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.refuses: int | None = None
        """A status of error that the server answers with, when it is set."""
        self.bodies: list[dict[str, Any]] = []
        self.keys: list[str | None] = []
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                endpoint.bodies.append(json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0")))))
                endpoint.keys.append(self.headers.get("Authorization"))
                if endpoint.refuses is not None:
                    answer: dict[str, Any] = {"error": {"message": "the key is not taken", "type": "invalid_request_error", "code": "invalid_api_key"}}
                else:
                    choice = {"index": 0, "message": endpoint.messages.pop(0), "finish_reason": "stop"}
                    answer = {"id": "c-1", "object": "chat.completion", "created": 1, "model": "the-model", "choices": [choice]}
                sent = json.dumps(answer).encode("utf-8")
                self.send_response(200 if endpoint.refuses is None else endpoint.refuses)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(sent)))
                self.end_headers()
                self.wfile.write(sent)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.serving = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.serving.serve_forever, kwargs={"poll_interval": 0.05})
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.serving.server_address[1]}/v1"

    def close(self) -> None:
        self.serving.shutdown()
        self.thread.join(10.0)
        self.serving.server_close()


@pytest.fixture
def endpoint() -> Iterator[Endpoint]:
    made = Endpoint()
    try:
        yield made
    finally:
        made.close()


async def test_agent_11_over_the_wire_the_decision_has_the_tools_closed_and_the_schema_as_its_response_format(
    refund: Protocol, endpoint: Endpoint
) -> None:
    turn = support_turn(refund)
    data = {"protocol": refund.content_hash, "message": "Approve", "keys": {"returnId": "R-1"}, "out": APPROVE}
    call = {"id": "call-1", "type": "function", "function": {"name": "order", "arguments": '{"order_id": "O-1"}'}}
    endpoint.messages += [
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "assistant", "content": "The item is unworn."},
        {"role": "assistant", "content": json.dumps({"result": {"kind": "Approve", "data": data}})},
    ]
    orders = Orders()
    model = OpenAIChatModel("the-model", provider=OpenAIProvider(base_url=endpoint.base, api_key="a-test-key"))
    assert await AgentActor(refund, model, tools=[orders.order])(turn) == data
    assert orders.asked == ["O-1"] and endpoint.keys == ["Bearer a-test-key"] * 3

    work, more, decision = endpoint.bodies
    assert work["model"] == "the-model" and [tool["function"]["name"] for tool in work["tools"]] == ["order"]
    assert work.get("tool_choice", "auto") == "auto" and "response_format" not in work
    assert [message["role"] for message in more["messages"]] == ["system", "user", "assistant", "tool"]
    # The decision: the same tools, closed, and the schema of the two messages.
    assert decision["tools"] == work["tools"] and decision["tool_choice"] == "none"
    assert decision["response_format"]["type"] == "json_schema"
    held = decision["response_format"]["json_schema"]["schema"]["properties"]["result"]["anyOf"]
    assert [one["properties"]["kind"]["const"] for one in held] == ["Approve", "Reject"]
    assert held[0]["properties"]["data"]["properties"]["keys"]["properties"] == {"returnId": {"const": "R-1"}}
    assert [message["role"] for message in decision["messages"]] == ["system", "user", "assistant", "tool", "assistant", "user"]


def by_the_book(info: AgentInfo) -> ModelResponse:
    """A model for the whole desk: it works in one sentence, and then it
    approves a return, or refunds it, whichever its request offers."""
    if info.model_request_parameters.output_mode != "native":
        return says("I have what I need.")
    if "Approve" in alternatives(info):
        return sends("Approve", {"decision": "approved", "label": "DHL-RET-1"})(info)
    return sends("Refund", {"amount": "89.90"})(info)


async def asked_by(dispatcher: Dispatcher) -> list[Any]:
    async with aclosing(dispatcher.run()) as run:
        return [asked async for asked in run]


async def test_agent_12_the_returns_desk_runs_to_its_end_with_the_harness_as_support(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = Host(log, [(refund, role) for role in ROLES])
    others = [actor for actor in desk.actors(refund) if actor[1] != "support"]
    support = AgentActor(refund, FunctionModel(lambda messages, info: by_the_book(info)))
    dispatcher = Dispatcher(host, log, [*others, (refund, "support", support)], policy=RetryPolicy(transient=TRANSIENT, permanent=PERMANENT))
    desk.begin(host, refund, 2)
    asked = await asked_by(dispatcher)
    assert all(one["failed"] is None for one in asked)
    sent = [str(one["submitted"]["outcome"].get("message")) for one in asked if one["role"] == "support" and one["submitted"] is not None]
    assert sorted(sent) == ["Approve", "Approve", "Refund", "Refund"]
    records = desk.whole(refund, log)
    assert sorted(records) == ["R-1", "R-2"] and all(Engine(refund).done(record) for record in records.values())


async def test_agent_13_a_model_that_gives_no_message_is_asked_again_and_then_its_turn_is_parked(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = Host(log, [(refund, role) for role in ROLES])
    silent = AgentActor(refund, FunctionModel(lambda messages, info: says("I would rather not say.")), attempts=2)
    told: list[Any] = []
    policy = RetryPolicy(transient=TRANSIENT, permanent=PERMANENT, attempts=2, delay=0.01)
    dispatcher = Dispatcher(host, log, [(refund, "support", silent)], policy=policy, escalate=told.append)
    desk.begin(host, refund, 2)
    asks = await asked_by(dispatcher)
    # Each return is asked for twice, as the policy says: a model does not answer the same twice, so no message is transient.
    assert sorted((one["keys"]["returnId"], one["attempt"]) for one in asks) == [("R-1", 1), ("R-1", 2), ("R-2", 1), ("R-2", 2)]
    assert all(one["failed"] is not None and (one["failed"]["error"], one["failed"]["kind"]) == ("NoMessageError", "transient") for one in asks)
    assert sorted((one["keys"]["returnId"], one["reason"], one["attempts"]) for one in told) == [("R-1", "exhausted", 2), ("R-2", "exhausted", 2)]
    assert all("'support' gave no message that it can send" in one["why"] for one in told)
    # No message was written for support.  The log has the protocol entry, the two openings (sent and received), and the two parked turns.
    kept = [entry.value for entry in log.read(0, 100)]
    assert [(one["form"], one["kind"]) for one in kept[5:]] == [("host.turn/1", "parked")] * 2 and len(kept) == 7


async def test_agent_14_the_errors_of_the_actor_are_of_two_kinds_and_a_request_that_the_endpoint_refuses_is_permanent(
    log: SqliteLog, refund: Protocol, desk: ModuleType, endpoint: Endpoint
) -> None:
    policy = RetryPolicy(transient=TRANSIENT, permanent=PERMANENT, attempts=3, delay=0.01)

    def kind(error: type[Exception]) -> str | None:
        if not issubclass(error, policy.failures):
            return None
        return "permanent" if issubclass(error, policy.permanent) else "transient"

    transient = (NoMessageError, UsageLimitExceeded, ModelConnectionError, ModelTimeoutError, ModelRateLimitError, ModelServerError)
    permanent = (ModelAuthenticationError, ModelNotFoundError, ModelContextWindowExceededError, ModelQuotaExceededError)
    assert [kind(error) for error in transient] == ["transient"] * 6 and [kind(error) for error in permanent] == ["permanent"] * 4
    # A fault of the program is of neither kind.
    assert kind(ValueError) is None and kind(KeyError) is None

    # Over the wire: the endpoint answers 401, and the turn is parked at the first ask.
    endpoint.refuses = 401
    host = Host(log, [(refund, role) for role in ROLES])
    model = OpenAIChatModel("the-model", provider=OpenAIProvider(base_url=endpoint.base, api_key="a-test-key"))
    told: list[Any] = []
    dispatcher = Dispatcher(host, log, [(refund, "support", AgentActor(refund, model))], policy=policy, escalate=told.append)
    desk.begin(host, refund, 1)
    (asked,) = await asked_by(dispatcher)
    assert asked["failed"] is not None and (asked["failed"]["error"], asked["failed"]["kind"], asked["failed"]["retry_after"]) == ("ModelAuthenticationError", "permanent", None)
    assert [(one["reason"], one["attempts"]) for one in told] == [("permanent", 1)] and "a-test-key" not in told[0]["why"]
    assert len(endpoint.bodies) == 1


def told(events: list[dict[str, Any]]) -> list[str]:
    """What an observer was told, in short: a step by its name, a text by
    who said it, a tool call by its name, and the other events by their
    type."""
    short: list[str] = []
    for event in events:
        kind = event["type"]
        if kind in ("STEP_STARTED", "STEP_FINISHED"):
            short.append(f"{kind[5:].lower()} {event['stepName']}")
        elif kind == "TEXT_MESSAGE_START":
            short.append(f"text {event['role']}")
        elif kind == "TOOL_CALL_START":
            short.append(f"call {event['toolCallName']}")
        elif kind == "TOOL_CALL_RESULT":
            short.append("result")
        elif kind == "CUSTOM":
            short.append(event["name"])
        elif kind not in ("TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END", "TOOL_CALL_ARGS", "TOOL_CALL_END"):
            short.append(kind)
    return short


async def test_agent_15_who_observes_is_told_each_thing_that_the_model_is_sent_and_answers(refund: Protocol) -> None:
    turn = support_turn(refund)
    heard: list[dict[str, Any]] = []
    turns: list[Any] = []

    def observe(of: Any, event: Any) -> None:
        turns.append(of)
        heard.append(dict(event))

    orders = Orders()
    script = Script(reads("O-1"), says("Bought on 20 October, unworn."), sends("Approve", {"decision": 7, "label": "L"}), sends("Approve", APPROVE))
    given = await AgentActor(refund, script.model, tools=[orders.order], observe=observe)(turn)
    assert given["out"] == APPROVE and all(of is turn for of in turns)
    # In order: the work, with what the model is told and asked, its call, what the tool gave and what it wrote;
    # then the decision, with an answer that the engine refused, what the model was told of it, and the answer that was taken.
    assert told(heard) == [
        "started work", "text system", "text user", "call order", "result", "text assistant", "usage", "finished work",
        "started decide", "text system", "text user", "text assistant", "refused", "text assistant", "usage", "finished decide",
    ]  # fmt: skip
    # Each event is AG-UI's, as JSON, with AG-UI's names.
    by_type: dict[str, list[dict[str, Any]]] = {}
    for event in heard:
        by_type.setdefault(event["type"], []).append(event)
    assert by_type["TOOL_CALL_START"] == [{"type": "TOOL_CALL_START", "toolCallId": "call-1", "toolCallName": "order"}]
    assert by_type["TOOL_CALL_ARGS"] == [{"type": "TOOL_CALL_ARGS", "toolCallId": "call-1", "delta": '{"order_id": "O-1"}'}]
    assert by_type["TOOL_CALL_END"] == [{"type": "TOOL_CALL_END", "toolCallId": "call-1"}]
    [result] = by_type["TOOL_CALL_RESULT"]
    assert result["toolCallId"] == "call-1" and result["role"] == "tool" and json.loads(result["content"]) == ORDERS["O-1"]
    # A text is whole, between its start and its end, under one name that no other text has.
    texts = by_type["TEXT_MESSAGE_CONTENT"]
    assert "Bought on 20 October, unworn." in [text["delta"] for text in texts] and any("Now decide." in text["delta"] for text in texts)
    names = [text["messageId"] for text in texts]
    assert len(set(names)) == len(names) == len(by_type["TEXT_MESSAGE_START"]) == len(by_type["TEXT_MESSAGE_END"])
    [refused] = [event for event in by_type["CUSTOM"] if event["name"] == "refused"]
    assert refused["name"] == "refused" and '"problem": "wrong type"' in refused["value"]["why"]
    usages = [event for event in by_type["CUSTOM"] if event["name"] == "usage"]
    assert [u["value"]["step"] for u in usages] == ["work", "decide"]
    assert usages[0]["value"]["requests"] == 2 and usages[0]["value"]["tool_calls"] == 1
    assert usages[1]["value"]["requests"] == 2 and usages[1]["value"]["tool_calls"] == 0

    # With nobody to tell, the turn is the same: the same requests, and the same message.
    again = Script(reads("O-1"), says("Bought on 20 October, unworn."), sends("Approve", {"decision": 7, "label": "L"}), sends("Approve", APPROVE))
    assert await AgentActor(refund, again.model, tools=[Orders().order])(turn) == given
    assert [shape(messages) for messages, _ in again.requests] == [shape(messages) for messages, _ in script.requests]

    # A turn that fails is told as far as it came, and each step that began is ended.
    heard.clear()
    with pytest.raises(NoMessageError):
        await AgentActor(refund, Script(says("Work."), says("no"), says("no")).model, attempts=2, observe=observe)(turn)
    assert told(heard)[-5:] == ["text assistant", "refused", "text assistant", "usage", "finished decide"] and told(heard).count("started decide") == 1

    # A subclass says a thing otherwise: here, no word of what the model is told.
    class Quiet(AgUi):
        def text_events(self, role: Any, text: str) -> list[Any]:
            return [] if role == "system" else super().text_events(role, text)

    heard.clear()
    await AgentActor(refund, Script(says("Work."), sends("Approve", APPROVE)).model, observe=observe, events=Quiet())(turn)
    assert "text system" not in told(heard) and "text user" in told(heard)

    # Who observes may be a coroutine function: it is awaited, so the model is asked again when it has been told.
    order: list[str] = []

    async def slowly(of: Any, event: Any) -> None:
        await asyncio.sleep(0)
        order.append(event["type"])

    script = Script(lambda info: order.append("request") or says("Work."), lambda info: order.append("request") or sends("Approve", APPROVE)(info))
    await AgentActor(refund, script.model, observe=slowly)(turn)
    assert order.index("STEP_STARTED") < order.index("request") and order[-1] == "STEP_FINISHED" and order.count("request") == 2
