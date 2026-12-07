"""The actor that a decision model drives (``docs/actors.md``, DEC-1 to
DEC-11).

No test reaches a model.  ``Scripted`` is a decision model of Pydantic AI
whose backend is the test: it answers each question with what the test
gave it.  One test goes over HTTP, to a server on this machine that the
test started.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import aclosing
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from charter.ail import Charters
from charter.protocol import ProtocolDocument
from charter.engine import Engine
from charter.model.protocol import Protocol
from pydantic_ai.exceptions import ModelAuthenticationError
from pydantic_ai.models.decision import (
    ChoiceAnswer,
    ChoiceQuestion,
    DecisionAnswer,
    DecisionModel,
    DecisionModelSettings,
    DecisionRequest,
    DecisionResponse,
    NoulAnswer,
    NoulQuestion,
)
from pydantic_ai.models.system_one import SystemOneModel
from pydantic_ai.providers.system_one import SystemOneProvider

from tinderbox.actors import PERMANENT, TRANSIENT, DecisionActor, LowConfidenceError, Prompts, UndecidedError
from tinderbox.host import Dispatcher, Host, RetryPolicy
from tinderbox.log import SqliteLog

INSTRUCTIONS = {
    "Route": "Send the ticket to the queue that handles it.",
    "Close": "Close a ticket that needs no work from the desk.",
    "urgent": "Must somebody look at this ticket today?",
    "tone": "The tone of the ticket.",
    "Route.tone": "How does the customer sound?",
}
TEXT = "I was charged twice for my order and I am furious."


class Scripted(DecisionModel):
    """A decision model that answers from ``picks``: for the name of a
    question, an option, or the probability of yes; with it, optionally,
    the probability of the option.  A question that has no pick gets its
    first option, or no.  It keeps each request."""

    def __init__(self, picks: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.picks = picks or {}
        self.requests: list[DecisionRequest] = []
        self.settings_seen: list[DecisionModelSettings] = []

    @property
    def model_name(self) -> str:
        return "scripted"

    @property
    def system(self) -> str:
        return "test"

    @property
    def base_url(self) -> str | None:
        return None

    async def decide(self, request: DecisionRequest, model_settings: DecisionModelSettings) -> DecisionResponse:
        self.requests.append(request)
        self.settings_seen.append(model_settings)
        answers: dict[str, DecisionAnswer] = {}
        for name, question in request.questions.items():
            pick = self.picks.get(name)
            if isinstance(question, NoulQuestion):
                answers[name] = NoulAnswer(noul=0.1 if pick is None else pick)
                continue
            assert isinstance(question, ChoiceQuestion)
            choice, probability = pick if isinstance(pick, tuple) else (pick, 0.9)
            choice = next(iter(question.criteria)) if choice is None else choice
            rest = [option for option in question.criteria if option != choice]
            probabilities = {choice: probability, **{option: (1 - probability) / len(rest) for option in rest}}
            answers[name] = ChoiceAnswer(choice=choice, confidence=probability, probabilities=probabilities)
        return DecisionResponse(answers=answers, model_name="scripted")


def triage_turn(triage: Protocol, text: str = TEXT, ticket: str = "T-1") -> Any:
    """The turn of ``triage`` after a ticket came in: it can route it or
    close it.  A turn is data; no host is needed to make one."""
    engine = Engine(triage)
    blank = engine.initial_record({})
    opened = engine.step(blank, Engine.fill(engine.enabled(blank, "intake")[0], {"ticket": ticket, "text": text}))
    record = engine.apply(blank, engine.receive(blank, engine.sent_message(opened["outcome"])))
    return {"protocol": triage.content_hash, "role": "triage", "templates": engine.enabled(record, "triage"), "record": record}


ROUTE = {"message": "Route", "Route.queue": "billing", "Route.tone": "upset", "Route.urgent": 0.9}


async def test_dec_1_a_turn_in_and_a_transaction_out_that_the_engine_accepts(triage: Protocol) -> None:
    turn = triage_turn(triage)
    model = Scripted(ROUTE)
    given = await DecisionActor(triage, model, "triage")(turn)
    assert given == {"protocol": triage.content_hash, "message": "Route", "keys": {"ticket": "T-1"}, "out": {"queue": "billing", "tone": "upset", "urgent": True}}
    assert Engine(triage).decide(turn["record"], given)["outcome"] == "accepted"
    # One request for the turn.
    assert len(model.requests) == 1

    # The other message, with its own values; no is ``False``.
    assert (await DecisionActor(triage, Scripted({"message": "Close", "Close.reason": "duplicate"}), "triage")(turn))["out"] == {"reason": "duplicate", "tone": "calm"}
    assert (await DecisionActor(triage, Scripted({**ROUTE, "Route.urgent": 0.2}), "triage")(turn))["out"]["urgent"] is False


async def test_dec_2_one_request_has_the_state_and_a_question_for_the_message_and_for_each_value(triage: Protocol, ontology: dict[str, Any]) -> None:
    turn = triage_turn(triage)
    model = Scripted(ROUTE)
    await DecisionActor(triage, model, "triage", brief="You sort the tickets of a software shop.", instructions=INSTRUCTIONS, ontology=ontology)(turn)
    (request,) = model.requests
    assert isinstance(request.state, str)
    assert "'triage'" in request.state and "'Triage'" in request.state and "You sort the tickets of a software shop." in request.state
    assert json.dumps(turn["record"], ensure_ascii=False, sort_keys=True) in request.state and TEXT in request.state
    # Which message: an option for each, described by the deployment's instruction of it.
    assert request.questions["message"] == ChoiceQuestion(
        instructions="Which message does 'triage' send now?",
        criteria={"Close": "Close a ticket that needs no work from the desk.", "Route": "Send the ticket to the queue that handles it."},
    )
    # Each value of each message.  An enumeration is a choice, with the descriptions of the ontology; a Boolean is yes or no.
    assert sorted(request.questions) == ["Close.reason", "Close.tone", "Route.queue", "Route.tone", "Route.urgent", "message"]
    assert request.questions["Route.queue"] == ChoiceQuestion(
        instructions="What is 'queue'? This is for the message 'Route': Send the ticket to the queue that handles it.",
        criteria={
            "billing": "Invoices, charges, payments and refunds.",
            "technical": "The product does not work as it should.",
            "account": "Signing in, passwords, and changes to an account.",
        },
    )
    # The instruction of a value is the deployment's: under ``Message.value`` first, then under the name of the value.
    assert request.questions["Route.urgent"] == NoulQuestion(
        instructions="Must somebody look at this ticket today? This is for the message 'Route': Send the ticket to the queue that handles it."
    )
    route_tone, close_tone = request.questions["Route.tone"], request.questions["Close.tone"]
    assert isinstance(route_tone, ChoiceQuestion) and isinstance(close_tone, ChoiceQuestion)
    assert str(route_tone.instructions).startswith("How does the customer sound?") and str(close_tone.instructions).startswith("The tone of the ticket.")
    assert str(request.questions["Close.reason"].instructions).startswith("What is 'reason'?")
    assert route_tone.criteria == {"calm": "The customer writes plainly.", "upset": "The customer is angry or distressed."}


async def test_dec_3_a_role_that_can_send_one_message_is_not_asked_which(shapes: Protocol) -> None:
    # A protocol of one message for the role, with a value that can be null and a Boolean that can be null.
    source = """
    protocol One {
      roles { asker: Agent; answerer: Agent; }
      bindings { id: String @key; size: ("small" | "large")?; maybe: Boolean?; flag: Boolean; }
      messages {
        asker -> answerer.Ask { out id; }
        answerer -> asker.Answer { in id; out size; out maybe; out flag; }
      }
    }
    """
    one = ProtocolDocument.from_json(Charters().documents(source)["One"]).protocol
    engine = Engine(one)
    blank = engine.initial_record({})
    asked = engine.step(blank, Engine.fill(engine.enabled(blank, "asker")[0], {"id": "a"}))
    record = engine.apply(blank, engine.receive(blank, engine.sent_message(asked["outcome"])))
    turn: Any = {"protocol": one.content_hash, "role": "answerer", "templates": engine.enabled(record, "answerer"), "record": record}

    model = Scripted({"Answer.size": "null", "Answer.maybe": "false", "Answer.flag": 0.7})
    given = await DecisionActor(one, model, "answerer")(turn)
    assert given["out"] == {"size": None, "maybe": False, "flag": True}
    (request,) = model.requests
    assert "message" not in request.questions and sorted(request.questions) == ["Answer.flag", "Answer.maybe", "Answer.size"]
    # A value that can be null has an option for null; with no ontology no option is described.
    size, maybe = request.questions["Answer.size"], request.questions["Answer.maybe"]
    assert isinstance(size, ChoiceQuestion) and size.criteria == {"small": None, "large": None, "null": None}
    assert isinstance(maybe, ChoiceQuestion) and list(maybe.criteria) == ["true", "false", "null"]
    assert isinstance(request.questions["Answer.flag"], NoulQuestion)


async def test_dec_4_only_what_the_model_answered_for_the_message_that_it_picked_is_read(triage: Protocol) -> None:
    turn = triage_turn(triage)
    # The model is sure of ``Route`` and of its values, and nearly indifferent about the reason of a ``Close`` that it does not send.
    model = Scripted({**ROUTE, "Close.reason": ("spam", 0.34), "Close.tone": ("calm", 0.5)})
    given = await DecisionActor(triage, model, "triage", threshold=0.6)(turn)
    assert given["message"] == "Route" and "reason" not in given["out"]


async def test_dec_5_a_pick_with_less_than_the_probability_that_is_asked_for_is_unsure(triage: Protocol) -> None:
    turn = triage_turn(triage)
    # The message.
    with pytest.raises(LowConfidenceError) as raised:
        await DecisionActor(triage, Scripted({**ROUTE, "message": ("Route", 0.55)}), "triage", threshold=0.6)(turn)
    assert raised.value.question == "message" and raised.value.probabilities == pytest.approx({"Route": 0.55, "Close": 0.45})
    assert str(raised.value) == "'triage' is undecided: its answer to 'message' has the probability 0.55, and 0.60 is asked for"
    # A value.
    with pytest.raises(LowConfidenceError) as raised:
        await DecisionActor(triage, Scripted({**ROUTE, "Route.queue": ("billing", 0.4)}), "triage", threshold=0.6)(turn)
    assert raised.value.question == "Route.queue"
    # Yes or no: the probability of the answer that is taken, whichever it is.
    with pytest.raises(LowConfidenceError) as raised:
        await DecisionActor(triage, Scripted({**ROUTE, "Route.urgent": 0.45}), "triage", threshold=0.6)(turn)
    assert raised.value.question == "Route.urgent" and raised.value.probabilities == pytest.approx({"true": 0.45, "false": 0.55})
    assert (await DecisionActor(triage, Scripted({**ROUTE, "Route.urgent": 0.3}), "triage", threshold=0.6)(turn))["out"]["urgent"] is False
    # At the threshold, and with no threshold, the pick is taken.
    assert (await DecisionActor(triage, Scripted({**ROUTE, "message": ("Route", 0.6)}), "triage", threshold=0.6)(turn))["message"] == "Route"
    assert (await DecisionActor(triage, Scripted({**ROUTE, "message": ("Route", 0.51)}), "triage")(turn))["message"] == "Route"
    with pytest.raises(ValueError, match="a probability, from 0 to 1"):
        DecisionActor(triage, Scripted(), "triage", threshold=1.5)


def test_dec_6_a_role_with_a_value_that_cannot_be_chosen_is_an_error_when_the_actor_is_made(triage: Protocol, refund: Protocol) -> None:
    # Support of the returns desk supplies text and an amount.
    with pytest.raises(ValueError) as raised:
        DecisionActor(refund, Scripted(), "support")
    said = str(raised.value)
    assert said.startswith("a decision model cannot act as 'support' of protocol 'Refund': ")
    assert "'label' (String) of 'Approve' is not a value that a decision model can choose" in said
    assert "'amount' (Decimal) of 'Refund' is not a value that a decision model can choose" in said
    # No decision model can act as the role of the ticket's text either; it can act as the role that only receives, and is never asked.
    with pytest.raises(ValueError, match="'text' \\(String\\) of 'Open'"):
        DecisionActor(triage, Scripted(), "intake")
    DecisionActor(triage, Scripted(), "desk")
    with pytest.raises(ValueError, match="'nobody' is not a role of protocol 'Triage'"):
        DecisionActor(triage, Scripted(), "nobody")


def test_dec_7_an_enumeration_of_the_ontology_describes_a_value_when_it_has_exactly_its_values(triage: Protocol, ontology: dict[str, Any]) -> None:
    actor = DecisionActor(triage, Scripted(), "triage", ontology=ontology)
    assert sorted(actor.descriptions) == ["queue", "reason", "tone"]
    assert actor.descriptions["reason"]["duplicate"] == "The same customer already has a ticket for this."
    # With no ontology nothing is described, and that is no error.
    assert DecisionActor(triage, Scripted(), "triage").descriptions == {}

    enumerations = ontology["enumerations"]
    # A value of the charter that the ontology does not have, or the other way round, is a mismatch.
    fewer = {"enumerations": {**enumerations, "Queue": enumerations["Queue"][:2]}}
    with pytest.raises(ValueError, match="no enumeration of the ontology has exactly the values \\['account', 'billing', 'technical'\\] of 'queue'"):
        DecisionActor(triage, Scripted(), "triage", ontology=fewer)
    with pytest.raises(ValueError, match="no enumeration of the ontology has exactly the values .* of 'tone'"):
        DecisionActor(triage, Scripted(), "triage", ontology={"enumerations": {name: values for name, values in enumerations.items() if name != "Tone"}})
    # Two enumerations with the same values: which one describes the value is not said.
    with pytest.raises(ValueError, match="the enumerations \\['Mood', 'Tone'\\] of the ontology both have the values of 'tone'"):
        DecisionActor(triage, Scripted(), "triage", ontology={"enumerations": {**enumerations, "Mood": enumerations["Tone"]}})
    # An ontology of another shape.
    with pytest.raises(ValueError, match="the enumeration 'Tone' is a list of objects"):
        DecisionActor(triage, Scripted(), "triage", ontology={"enumerations": {"Tone": ["calm", "upset"]}})
    # A description can be left out.
    bare = {"enumerations": {**enumerations, "Tone": [{"value": "calm"}, {"value": "upset"}]}}
    assert DecisionActor(triage, Scripted(), "triage", ontology=bare).descriptions["tone"] == {"calm": None, "upset": None}


async def test_dec_8_a_deployment_changes_the_state_and_the_questions_and_edits_no_source(triage: Protocol) -> None:
    prompts = Prompts(
        templates={
            "state": "Ticket: {{ record.cells[0]['values'].text }}",
            "choose": "Was tut {{ role }}?",
            "value": "{{ offer.message }} / {{ supply.name }} ({{ supply.kind }})",
        }
    )
    model = Scripted(ROUTE)
    await DecisionActor(triage, model, "triage", prompts=prompts)(triage_turn(triage))
    (request,) = model.requests
    assert request.state == f"Ticket: {TEXT}"
    assert request.questions["message"].instructions == "Was tut triage?"
    assert request.questions["Route.queue"].instructions == 'Route / queue (one of "billing", "technical", "account")'
    assert request.questions["Route.urgent"].instructions == "Route / urgent (Boolean)"

    # The settings of the actor go with the request, over those of the model.
    model = Scripted(ROUTE)
    await DecisionActor(triage, model, "triage", settings=DecisionModelSettings(timeout=5.0))(triage_turn(triage))
    assert model.settings_seen == [{"timeout": 5.0}]


async def test_dec_9_an_answer_that_does_not_fit_and_a_choice_that_the_engine_does_not_accept_are_undecided(triage: Protocol) -> None:
    turn = triage_turn(triage)
    with pytest.raises(UndecidedError, match="the answer to 'Route.queue' does not fit its question"):
        await DecisionActor(triage, Scripted({**ROUTE, "Route.queue": "sales"}), "triage")(turn)
    with pytest.raises(UndecidedError, match="the answer to 'message' does not fit its question"):
        await DecisionActor(triage, Scripted({**ROUTE, "message": "Escalate"}), "triage")(turn)
    # An answer of another kind than its question.

    class YesToAll(Scripted):
        async def decide(self, request: DecisionRequest, model_settings: DecisionModelSettings) -> DecisionResponse:
            return DecisionResponse(answers={name: NoulAnswer(noul=0.9) for name in request.questions}, model_name="scripted")

    with pytest.raises(UndecidedError, match="the answer to 'message' does not fit its question"):
        await DecisionActor(triage, YesToAll(), "triage")(turn)
    # A turn whose record is not the one that its templates are of: the engine refuses what the model chose.
    blank = Engine(triage).initial_record({})
    with pytest.raises(UndecidedError, match="'triage' is undecided: the engine does not accept what it chose: ") as raised:
        other: Any = {**turn, "record": blank}
        await DecisionActor(triage, Scripted(ROUTE), "triage")(other)
    assert not isinstance(raised.value, LowConfidenceError)
    with pytest.raises(ValueError, match="a turn: "):
        nobody: Any = {**turn, "role": "nobody"}
        await DecisionActor(triage, Scripted(), "triage")(nobody)


class Endpoint:
    """An HTTP server on a free port of this machine that speaks
    ``/v1/systemone``: it keeps each request and answers each question, a
    choice with its last option and a yes or no with 0.9."""

    def __init__(self) -> None:
        self.refuses: int | None = None
        self.requests: list[dict[str, Any]] = []
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                endpoint.requests.append({"path": self.path, "key": self.headers.get("Authorization"), "body": body})
                if endpoint.refuses is not None:
                    answer: dict[str, Any] = {"error": {"message": "the key is not taken"}}
                else:
                    answers: dict[str, Any] = {}
                    for name, question in body["questions"].items():
                        if question["type"] == "noul":
                            answers[name] = {"type": "noul", "noul": 0.9}
                        else:
                            options = list(question["criteria"])
                            share = 0.1 / (len(options) - 1)
                            answers[name] = {"type": "choice", "choice": options[-1], "confidence": 0.9, "probabilities": {option: (0.9 if option == options[-1] else share) for option in options}}
                    answer = {"model": body["model"], "answers": answers, "usage": {"input_tokens": 100}}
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


async def test_dec_10_over_the_wire_the_request_is_a_state_and_typed_questions_and_the_answers_are_a_transaction(
    triage: Protocol, ontology: dict[str, Any], endpoint: Endpoint
) -> None:
    model = SystemOneModel("the-model", provider=SystemOneProvider(base_url=endpoint.base, api_key="a-test-key"))
    given = await DecisionActor(triage, model, "triage", ontology=ontology)(triage_turn(triage))
    # The server picks the last option of each question: ``Route``, the account queue, an upset customer, and yes.
    assert given == {"protocol": triage.content_hash, "message": "Route", "keys": {"ticket": "T-1"}, "out": {"queue": "account", "tone": "upset", "urgent": True}}
    (posted,) = endpoint.requests
    assert posted["path"] == "/v1/systemone" and posted["key"] == "Bearer a-test-key"
    body = posted["body"]
    assert body["model"] == "the-model" and TEXT in body["state"]
    assert body["questions"]["message"] == {
        "type": "choice",
        "criteria": {"Close": None, "Route": None},
        "instructions": "Which message does 'triage' send now?",
    }
    assert body["questions"]["Route.urgent"]["type"] == "noul" and "criteria" not in body["questions"]["Route.urgent"]
    assert body["questions"]["Close.reason"]["criteria"]["spam"] == "Advertising or abuse; not from a customer."

    # A request that the endpoint refuses is Pydantic AI's error, and it is permanent.
    endpoint.refuses = 401
    with pytest.raises(ModelAuthenticationError) as raised:
        await DecisionActor(triage, model, "triage")(triage_turn(triage))
    policy = RetryPolicy(transient=TRANSIENT, permanent=PERMANENT)
    assert policy.kind(raised.value) == "permanent" and "a-test-key" not in str(raised.value)


async def test_dec_11_the_tickets_are_sorted_by_the_dispatcher_and_an_unsure_turn_is_parked_at_once(log: SqliteLog, triage: Protocol) -> None:
    found = triage.content_hash
    host = Host(log, [(triage, role) for role in ("intake", "triage", "desk")])
    # The model is sure of the first ticket and not of the second.
    sure = {"message": "Close", "Close.reason": "spam", "Close.tone": "calm"}

    class ByTicket(Scripted):
        async def decide(self, request: DecisionRequest, model_settings: DecisionModelSettings) -> DecisionResponse:
            self.picks = sure if "T-1" in str(request.state) else {**ROUTE, "message": ("Route", 0.52)}
            return await super().decide(request, model_settings)

    told: list[Any] = []
    policy = RetryPolicy(transient=TRANSIENT, permanent=PERMANENT, attempts=3, delay=0.01)
    dispatcher = Dispatcher(host, log, [(triage, "triage", DecisionActor(triage, ByTicket(), "triage", threshold=0.6))], policy=policy, escalate=told.append)
    for ticket, text in (("T-1", "WIN A FREE PHONE"), ("T-2", "Something is off with my invoice, or maybe my login.")):
        opening = host.opening(found, "intake")
        assert opening is not None
        host.submit("intake", Engine.fill(opening["templates"][0], {"ticket": ticket, "text": text}))
    async with aclosing(dispatcher.run()) as run:
        first, second = [asked async for asked in run]
    assert first["submitted"] is not None and first["submitted"]["outcome"].get("out") == {"reason": "spam", "tone": "calm"}
    # A decision model gives the same answer for the same state: an unsure turn is permanent, and a person is told.
    assert second["failed"] is not None and (second["failed"]["error"], second["failed"]["kind"], second["failed"]["retry_after"]) == ("LowConfidenceError", "permanent", None)
    assert [(one["keys"], one["reason"], one["attempts"]) for one in told] == [({"ticket": "T-2"}, "permanent", 1)]
    assert "its answer to 'message' has the probability 0.52, and 0.60 is asked for" in told[0]["why"]
    # The first ticket is done; the second waits, parked, in the log.
    records = {record["entry"]["ticket"]: record for record in host.records(found, "triage")}
    assert Engine(triage).done(records["T-1"]) and not Engine(triage).done(records["T-2"])
    assert host.parked() == told


async def test_dec_12_confidence_parameter_carries_minimum_probability_in_band() -> None:
    charter = """
    protocol Banded {
      roles { intake: Agent; classifier: Agent; policy: Agent; }
      bindings {
        id: String @key;
        text: String;
        kind: "bug" | "feature";
        actionable: Boolean;
        confidence: Float;
      }
      messages {
        intake -> classifier.Open { out id; out text; }
        classifier -> policy.Classify { in id; in text; out kind; out actionable; out confidence; }
      }
    }
    """

    def make_turn(proto: Protocol) -> Any:
        engine = Engine(proto)
        blank = engine.initial_record({})
        opened = engine.step(blank, Engine.fill(engine.enabled(blank, "intake")[0], {"id": "T-1", "text": "Fix crash"}))
        record = engine.apply(blank, engine.receive(blank, engine.sent_message(opened["outcome"])))
        return {"protocol": proto.content_hash, "role": "classifier", "templates": engine.enabled(record, "classifier"), "record": record}

    protocol = Charters().compile(charter)["Banded"]
    turn = make_turn(protocol)

    # Without confidence= configured, Float OUT parameter is rejected at construction.
    with pytest.raises(ValueError, match="confidence"):
        DecisionActor(protocol, Scripted(), "classifier")

    # Misconfigured confidence name or non-scalar confidence type fails fast.
    with pytest.raises(ValueError, match="no outgoing message"):
        DecisionActor(protocol, Scripted(), "classifier", confidence="missing")
    with pytest.raises(ValueError, match="cannot carry a confidence value"):
        DecisionActor(protocol, Scripted(), "classifier", confidence="kind")

    # With confidence="confidence", no question is asked for it and min(probs) is populated in-band.
    model = Scripted({"Classify.kind": ("bug", 0.94), "Classify.actionable": 0.25})  # false has p = 0.75
    tx = await DecisionActor(protocol, model, "classifier", confidence="confidence")(turn)
    assert "Classify.confidence" not in model.requests[0].questions
    assert tx["out"] == {"kind": "bug", "actionable": False, "confidence": 0.75}

    # Decimal/String confidence parameter formats cleanly as a decimal string.
    dec_protocol = Charters().compile(charter.replace("confidence: Float;", "confidence: Decimal;"))["Banded"]
    dec_turn = make_turn(dec_protocol)
    dec_tx = await DecisionActor(dec_protocol, Scripted({"Classify.kind": ("bug", 0.94), "Classify.actionable": 0.25}), "classifier", confidence="confidence")(dec_turn)
    assert dec_tx["out"] == {"kind": "bug", "actionable": False, "confidence": "0.7500"}
