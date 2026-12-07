"""A role that a person acts as: a turn as a form, and a post as a
transaction (``docs/actors.md``, ACTOR-1 to ACTOR-6)."""

from __future__ import annotations

import json
from types import ModuleType
from typing import Any, cast

import pytest
from conftest import answer_turn, forms
from charter.adapters.schemas import Schemas
from charter.engine import Engine
from charter.model.protocol import Protocol

from tinderbox.actors import Turn, describe_schema, form, record_values, template_of, template_values, transaction, turn_values, validate_turn
from tinderbox.host import Host
from tinderbox.log import SqliteLog

ROLES = ("customer", "support", "carrier", "payments", "finance")


def test_actor_1_a_turn_is_checked_before_it_is_read(refund: Protocol, shapes: Protocol) -> None:
    turn = answer_turn(shapes)
    assert validate_turn(shapes, turn) is turn
    for wrong, match in [
        ("a turn", "an object with exactly"),
        ({**turn, "extra": 1}, "an object with exactly"),
        ({name: value for name, value in turn.items() if name != "record"}, "an object with exactly"),
        ({**turn, "role": "nobody"}, "'nobody' is not a role of protocol 'Shapes'"),
        ({**turn, "templates": []}, "one or more message templates"),
        ({**turn, "record": "none"}, "its record is an object"),
    ]:
        with pytest.raises(ValueError, match=match):
            validate_turn(shapes, wrong)
    with pytest.raises(ValueError, match="it is of protocol .* and this is protocol 'Refund'"):
        form(refund, turn)
    assert template_of(turn, "Answer", {"id": "a"}) is turn["templates"][0]  # type: ignore[arg-type]
    assert template_of(turn, "Answer", {"id": "b"}) is None  # type: ignore[arg-type]
    assert template_of(turn, "Ask", {"id": "a"}) is None  # type: ignore[arg-type]
    assert template_of(turn, "Answer", "a") is None  # type: ignore[arg-type]


def test_actor_2_a_turn_is_one_form_for_each_message_and_its_post_is_a_transaction_that_the_engine_accepts(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = Host(log, [(refund, role) for role in ROLES])
    desk.begin(host, refund, 1)
    (turn,) = host.turns(refund.content_hash, "support")
    html = form(refund, turn, action="/send", instructions={"Approve": "Approve when the item is unworn."})
    approve, reject = forms(html)
    assert (approve["action"], approve["method"]) == ("/send", "post")
    assert approve["hidden"] == {"message": "Approve", "keys": '{"returnId": "R-1"}'}
    assert reject["hidden"]["message"] == "Reject"
    assert sorted(approve["inputs"]) == ["out.decision", "out.label"]
    assert sorted(reject["inputs"]) == ["out.decision", "out.rejection", "out.settlement"]
    # What the message reads is shown, and it is not an input.
    assert "<dt>item</dt><dd>Trail Runner shoes, size 44</dd><dt>reason</dt><dd>A full size too small</dd><dt>returnId</dt><dd>R-1</dd>" in html
    assert "<p>Approve when the item is unworn.</p>" in html
    assert "<script" not in html and "<style" not in html

    posted = {**approve["hidden"], "out.decision": "approved", "out.label": "DHL-1"}
    given = transaction(refund, turn, posted)
    assert given == {"protocol": refund.content_hash, "message": "Approve", "keys": {"returnId": "R-1"}, "out": {"decision": "approved", "label": "DHL-1"}}
    assert host.submit("support", given)["outcome"]["outcome"] == "accepted"


def test_actor_3_each_shape_of_value_has_an_input_of_its_kind(shapes: Protocol) -> None:
    turn = answer_turn(shapes)
    (answer,) = forms(form(shapes, turn))
    inputs = {name.removeprefix("out."): given for name, given in answer["inputs"].items()}
    shown = {name: (given["tag"], given.get("type"), "required" in given) for name, given in inputs.items()}
    assert shown == {
        "amount": ("input", "text", True),
        "at": ("input", "text", True),
        "count": ("input", "number", True),
        "data": ("textarea", None, True),
        "day": ("input", "date", True),
        "flag": ("input", "checkbox", False),
        "maybe": ("select", None, False),
        "note": ("input", "text", False),
        "priority": ("select", None, True),
        "score": ("input", "number", True),
        "size": ("select", None, False),
        "tags": ("textarea", None, True),
        "total": ("textarea", None, True),
    }
    assert (inputs["count"]["step"], inputs["score"]["step"]) == ("1", "any")
    assert answer["options"] == {
        "out.maybe": ["", "true", "false"], "out.priority": ["low", "normal", "high"], "out.size": ["", "small", "large"],
    }
    properties = Schemas(shapes).supply(turn["templates"][0])["properties"]
    assert {name: given["title"] for name, given in inputs.items()} == {name: describe_schema(properties[name]) for name in inputs}
    assert {name: describe_schema(properties[name]) for name in inputs} == {
        "amount": "Decimal", "at": "DateTime", "count": "Integer", "data": "JSON", "day": "Date", "flag": "Boolean",
        "maybe": "Boolean or null", "note": "String or null", "priority": 'one of "low", "normal", "high"', "score": "Float",
        "size": 'one of "small", "large" or null', "tags": "a list", "total": "an object",
    }


FILLED = {
    "message": "Answer", "keys": '{"id": "a"}',
    "out.amount": "12.5", "out.at": "2026-11-05T15:30:00Z", "out.count": "-3", "out.data": '{"x": [1, true]}', "out.day": "2026-11-05",
    "out.flag": "true", "out.maybe": "false", "out.note": "a note", "out.priority": "high", "out.score": "2.5e3",
    "out.size": "large", "out.tags": '["a", "b"]', "out.total": '{"amount": "9.99", "currency": "EUR"}',
}


def test_actor_4_what_is_posted_becomes_a_json_value_of_each_type(shapes: Protocol) -> None:
    turn = answer_turn(shapes)
    engine = Engine(shapes)
    given = transaction(shapes, turn, FILLED)
    assert given["out"] == {
        "amount": "12.5", "at": "2026-11-05T15:30:00Z", "count": -3, "data": {"x": [1, True]}, "day": "2026-11-05", "flag": True,
        "maybe": False, "note": "a note", "priority": "high", "score": 2500.0, "size": "large", "tags": ["a", "b"],
        "total": {"amount": "9.99", "currency": "EUR"},
    }
    assert engine.decide(turn["record"], given)["outcome"] == "accepted"

    # A box that is not ticked is false.  An empty input of a value that can be null is null.  A String can be empty.
    empty = {name: value for name, value in FILLED.items() if name != "out.flag"} | {"out.maybe": "", "out.note": "", "out.size": ""}
    given = transaction(shapes, turn, empty)
    assert (given["out"]["flag"], given["out"]["maybe"], given["out"]["note"], given["out"]["size"]) == (False, None, None, None)
    assert engine.decide(turn["record"], given)["outcome"] == "accepted"


def test_actor_5_what_does_not_read_as_a_value_is_passed_on_and_the_engine_says_where(shapes: Protocol) -> None:
    turn = answer_turn(shapes)
    wrong = FILLED | {"out.count": "three", "out.score": "fast", "out.data": "{broken", "out.priority": "urgent", "out.amount": "12,50", "out.day": ""}
    given = transaction(shapes, turn, wrong)
    assert (given["out"]["count"], given["out"]["score"], given["out"]["data"], given["out"]["day"]) == ("three", "fast", "{broken", "")
    outcome: Any = Engine(shapes).decide(turn["record"], given)
    assert outcome["outcome"] == "malformed"
    # `data` is JSON, and a text is a JSON value: the engine takes "{broken" as the string that it is.
    assert [problem["at"] for problem in outcome["problems"]] == [["out", "amount"], ["out", "count"], ["out", "day"], ["out", "priority"], ["out", "score"]]
    # A field that is not posted at all is an empty one.
    missing = {name: value for name, value in FILLED.items() if name != "out.tags"}
    assert transaction(shapes, turn, missing)["out"]["tags"] == ""


def test_actor_6_the_message_and_the_keys_are_the_turns_and_text_is_escaped(shapes: Protocol) -> None:
    turn = answer_turn(shapes)
    for stale, why in [
        ({**FILLED, "message": "Ask"}, "another message"),
        ({**FILLED, "keys": '{"id": "b"}'}, "another enactment"),
        ({**FILLED, "keys": "a"}, "keys that are not JSON"),
        ({name: value for name, value in FILLED.items() if name != "keys"}, "no keys"),
    ]:
        with pytest.raises(ValueError, match="the form is not of this turn"):
            transaction(shapes, turn, stale)
        assert why
    # A post cannot add a value that the message does not supply, nor change what it reads.
    assert sorted(transaction(shapes, turn, {**FILLED, "out.text": "changed", "in.text": "changed", "out.extra": "1"})["out"]) == sorted(
        turn["templates"][0]["supply"]
    )

    odd = answer_turn(shapes, text='<script>alert("x")</script> & \'more\'', name='a"><b>')
    html = form(shapes, odd, action='/send?a=1&b="2"')
    assert "<script>" not in html and "<b>" not in html
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; &#x27;more&#x27;" in html
    (answer,) = forms(html)
    # A browser reads back what was written: the action, and the keys as JSON.
    assert answer["action"] == '/send?a=1&b="2"'
    assert json.loads(answer["hidden"]["keys"]) == {"id": 'a"><b>'}
    posted = {name: value for name, value in FILLED.items() if name != "keys"} | {"keys": answer["hidden"]["keys"]}
    assert transaction(shapes, odd, posted)["keys"] == {"id": 'a"><b>'}


def test_actor_turn_template_and_record_values_helpers(shapes: Protocol) -> None:
    """``template_values``, ``record_values``, and ``turn_values`` exported from
    ``tinderbox.actors`` merge ``@key`` and ``in`` bindings uniformly."""
    turn = cast(
        Turn,
        {
            "protocol": shapes.content_hash,
            "role": "b",
            "templates": [{"protocol": shapes.content_hash, "message": "Answer", "keys": {"id": "S-1"}, "in": {"text": "hello"}, "supply": ["ok"]}],
            "record": {
                "protocol": shapes.content_hash,
                "seed": {},
                "entry": {"id": "S-1"},
                "cells": [{"messages": ["Send"], "values": {"text": "hello"}}],
            },
        },
    )
    assert template_values(turn["templates"][0]) == {"id": "S-1", "text": "hello"}
    assert record_values(turn["record"]) == {"id": "S-1", "text": "hello"}
    assert turn_values(turn) == {"id": "S-1", "text": "hello"}
    assert turn_values(turn, "Answer") == {"id": "S-1", "text": "hello"}
    with pytest.raises(KeyError):
        turn_values(turn, "Missing")
