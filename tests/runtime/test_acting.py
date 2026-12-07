"""The runtime as somebody from outside uses it (``docs/runtime.md``,
ACT-1 to ACT-5): as one role, and as an operator."""

from __future__ import annotations

import json
from typing import Any

import pytest
from charter.engine import Engine
from charter.model.protocol import Protocol
from runtime_data import DESK, ACTORS, QUICK, Flaky, done, assigned, sent, until
from test_runtime import running

from tinderbox.host import RetryPolicy, Turn
from tinderbox.log import SqliteLog
from tinderbox.gate import PermissionDeniedError, Scopes
from tinderbox.runtime import CONSUMERS, LOG, NOUNS, OWNER, PARKED, RoleClient, Runtime, UnauthorizedRoleError, UnknownRoleError

R1 = {"returnId": "R-1"}


def named(turn: Turn, message: str) -> Any:
    return next(template for template in turn["templates"] if template["message"] == message)


def test_act_1_a_role_of_a_protocol_acts_and_nothing_else_does(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund])
    support = runtime.acting("Refund/support")
    assert isinstance(support, RoleClient) and (support.name, support.role, support.protocol) == ("Refund/support", "support", refund)
    # A role that is no role of a protocol here: also an operator's, and a role by its bare name.
    for name in ("operator", "support", "Order/buyer", "Refund/nobody", ""):
        with pytest.raises(UnauthorizedRoleError, match="is no role of a protocol here"):
            runtime.acting(name)
    assert issubclass(UnauthorizedRoleError, PermissionError)


def test_act_2_a_role_sees_its_own_turns_and_records(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund])
    support, customer, carrier = runtime.acting("Refund/support"), runtime.acting("Refund/customer"), runtime.acting("Refund/carrier")
    # The customer can begin an enactment, and support cannot.
    opening = customer.opening()
    assert opening is not None and customer.keys(opening) == {} and support.opening() is None
    assert support.turns() == [] and customer.turns() == []
    DESK.begin(runtime.host, refund, 3)
    # Support has a turn for each return, the one that began first here first; the carrier has none yet.
    turns = support.turns()
    assert [support.keys(turn) for turn in turns] == [{"returnId": "R-1"}, {"returnId": "R-2"}, {"returnId": "R-3"}] and carrier.turns() == []
    assert all(turn["role"] == "support" and {template["message"] for template in turn["templates"]} == {"Approve", "Reject"} for turn in turns)
    assert [support.keys(turn) for turn in support.turns(limit=2)] == [{"returnId": "R-1"}, {"returnId": "R-2"}]
    with pytest.raises(ValueError, match="a limit is 1 or more"):
        support.turns(limit=0)
    # Its record of one enactment, which is the record of its turn; of an enactment that it has no part in, none.
    assert support.record(R1) == turns[0]["record"] and support.record({"returnId": "R-9"}) is None and carrier.record(R1) is None


def test_act_3_a_message_is_sent_as_the_role_and_the_entry_says_who_sent_it(log: SqliteLog, refund: Protocol) -> None:
    runtime = Runtime(log, [refund])
    DESK.begin(runtime.host, refund, 1)
    support, carrier = runtime.acting("Refund/support"), runtime.acting("Refund/carrier")
    [turn] = support.turns()
    approve = Engine.fill(named(turn, "Approve"), {"decision": "approved", "label": "DHL-RET-R-1"})
    reject = Engine.fill(named(turn, "Reject"), {"decision": "rejected", "rejection": "worn", "settlement": "none"})

    first = support.submit(approve, by="alice")
    assert first["outcome"]["outcome"] == "accepted" and first["offset"] == 2
    # The entry of the message says who sent it; the entry of its delivery says which entry it delivers.
    assert [kept.value["envelope"] for kept in log.read(2, 2)] == [{"by": "alice"}, {"sent_at": 2}]
    # The same message again is the engine's ``duplicate``; one that the record does not allow any more is ``refused``.  Nothing is written.
    assert support.submit(approve, by="alice")["outcome"] == {"outcome": "duplicate"}
    second = support.submit(reject, by="bob")
    assert second["outcome"]["outcome"] == "refused" and second["offset"] is None and log.end() == 4
    # What is no transaction is the engine's ``malformed``.
    assert support.submit({**approve, "out": "nothing"}, by="alice")["outcome"]["outcome"] == "malformed"

    # A message that another role sends is an error, as the host has it; and so is a transaction of another protocol.
    with pytest.raises(ValueError, match="'carrier' does not send 'Approve'"):
        carrier.submit(approve, by="carol")
    for wrong in ({**approve, "protocol": "sha256:another"}, {"message": "Approve"}, "Approve", None):
        with pytest.raises(ValueError, match="a message of 'Refund/support' is of protocol 'Refund'"):
            support.submit(wrong, by="alice")
    assert log.end() == 4


async def test_act_4_an_operator_sees_the_parked_turns_and_releases_one_while_the_runtime_runs(log: SqliteLog, refund: Protocol) -> None:
    mended = False

    def support(turn: Turn) -> Any:
        if not mended:
            raise Flaky("the endpoint is down")
        return ACTORS["support"](turn)

    runtime = Runtime(log, [refund], idle=QUICK, policy=RetryPolicy(transient=(Flaky,), attempts=1))
    # The nouns are the runtime's own, each with its owner before a dot.
    assert (OWNER, NOUNS) == ("runtime", {"log", "parked", "consumers"}) and (LOG, PARKED, CONSUMERS) == ("runtime.log", "runtime.parked", "runtime.consumers")
    # To see the parked turns takes the scope to read them.  No other does: none on an entity type, none with a `*` for
    # the noun, none on another noun of the runtime, and to write is not to read.
    for held in (Scopes(), Scopes(["Order:read", "*:read", "*:*", "runtime.consumers:read", "runtime.log:read", "runtime.parked:write"])):
        with pytest.raises(PermissionDeniedError, match="no scope lets a caller read runtime.parked: it takes runtime.parked:read"):
            runtime.operating(held).parked()
    # To release one takes the scope to write them, and to read them does not give it.
    with pytest.raises(PermissionDeniedError, match="no scope lets a caller write runtime.parked: it takes runtime.parked:write"):
        runtime.operating(Scopes(["runtime.parked:read", "*:write"])).release("Refund/support", R1)
    assert issubclass(PermissionDeniedError, PermissionError)
    operator = runtime.operating(Scopes(["runtime.parked:read", "runtime.parked:write"]))
    assert operator.parked() == [] and runtime.operating(Scopes(["runtime.parked:*"])).parked() == [] and operator.scopes == Scopes(["runtime.parked:read", "runtime.parked:write"])

    DESK.begin(runtime.host, refund, 2)
    with assigned(runtime, {**ACTORS, "support": support}):
        async with running(runtime):
            await until(lambda: len(operator.parked()) == 2)
            # Each with its role by the name of its protocol, in the order in which they were parked.
            parked = operator.parked()
            assert [(one["role"], one["keys"]) for one in parked] == [("Refund/support", {"returnId": "R-1"}), ("Refund/support", {"returnId": "R-2"})]
            assert sorted(parked[0]) == ["attempts", "cause", "error", "keys", "reason", "role", "why"] and parked[0]["why"] == "the endpoint is down"
            # What is not parked, and a role that the runtime does not have.
            assert operator.release("Refund/support", {"returnId": "R-9"}) is False and operator.release("Refund/carrier", R1) is False
            with pytest.raises(UnknownRoleError):
                operator.release("Refund/nobody", R1)
            # Released while the runtime runs, when what was wrong is mended: the turn is asked at once.
            mended = True
            assert operator.release("Refund/support", R1) is True
            await until(lambda: done(refund, log) == ["R-1"])
            assert [one["keys"] for one in operator.parked()] == [{"returnId": "R-2"}]
            assert ("support", "Approve", "R-1") in sent(log)
    assert json.dumps(operator.parked())  # what an operator is shown is JSON


async def test_act_5_a_person_and_the_actors_take_part_in_one_enactment(log: SqliteLog, refund: Protocol) -> None:
    # Support has no actor: a person acts as it.  The other roles are functions, and are asked as the log says.
    runtime = Runtime(log, [refund], idle=QUICK)
    desk = runtime.acting("Refund/support")
    with assigned(runtime, {role: actor for role, actor in ACTORS.items() if role != "support"}):
        async with running(runtime):
            # The customer begins, through its own role.
            customer = runtime.acting("Refund/customer")
            opening = customer.opening()
            assert opening is not None
            assert customer.submit(Engine.fill(named(opening, "RequestReturn"), DESK.request(1)), by="the customer")["outcome"]["outcome"] == "accepted"
            [turn] = desk.turns()
            assert desk.submit(Engine.fill(named(turn, "Approve"), {"decision": "approved", "label": "DHL-RET-R-1"}), by="alice")["outcome"]["outcome"] == "accepted"
            # The customer ships and the carrier receives, each asked by the dispatcher; then it is the person's turn again.
            await until(lambda: len(desk.turns()) == 1 and {template["message"] for template in desk.turns()[0]["templates"]} == {"Refund", "Escalate"})
            [turn] = desk.turns()
            assert desk.submit(Engine.fill(named(turn, "Refund"), {"amount": "89.90"}), by="alice")["outcome"]["outcome"] == "accepted"
            await until(lambda: done(refund, log) == ["R-1"])
    assert desk.turns() == []
