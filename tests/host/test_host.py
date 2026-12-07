"""The host: records kept in a log (``docs/host.md``)."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from charter.engine import Engine
from charter.engine.errors import InvalidSeed
from charter.model.protocol import Protocol

from tinderbox.host import FORM, ConcurrentWriterError, Dispatcher, DispatchResult, Host, InvalidLogEntryError
from tinderbox.log import SqliteLog

# Each test runs with its hosts on the rows in memory, and again with them on a state in a SQLite file.
pytestmark = pytest.mark.usefixtures("on_each_state")

ROLES = ("customer", "support", "carrier", "payments", "finance")


def all_roles(protocol: Protocol) -> list[tuple[Protocol, str]]:
    return [(protocol, role) for role in ROLES]


def values(log: SqliteLog) -> list[dict[str, Any]]:
    return [kept.value for kept in log.read(0, 10_000)]


def first(host: Host, protocol: str, role: str, seed: dict[str, Any] | None = None) -> Any:
    """The first template of the turn that begins an enactment."""
    opening = host.opening(protocol, role, seed)
    assert opening is not None
    return opening["templates"][0]


def records(host: Host, protocol: Protocol) -> dict[str, list[Any]]:
    return {role: host.records(protocol.content_hash, role) for role in ROLES}


def asked_by(dispatcher: Dispatcher) -> list[DispatchResult]:
    """What *dispatcher* asks to the end of its log.  The tests of the host
    are not coroutines, so the dispatcher gets a loop here."""

    async def all_of_them() -> list[DispatchResult]:
        return [asked async for asked in dispatcher.run()]

    return asyncio.run(all_of_them())


def one_return(log: SqliteLog, refund: Protocol, desk: ModuleType) -> Host:
    """A host with every role, after one return that support approves."""
    host = Host(log, all_roles(refund))
    dispatcher = Dispatcher(host, log, desk.actors(refund))
    assert desk.begin(host, refund, 1) == ["R-1"]
    for asked in asked_by(dispatcher):
        assert asked["submitted"] is None or asked["submitted"]["outcome"]["outcome"] == "accepted"
    return host


# -- one host ----------------------------------------------------------------------


def test_host_1_each_accepted_message_is_an_entry_for_its_sender_and_one_for_its_receiver(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    one_return(log, refund, desk)
    entries = values(log)
    assert entries[0]["form"] == "host.protocol/1" and entries[0]["kind"] == "defined" and entries[0]["protocol"] == refund.content_hash
    messages = entries[1:]
    assert [(e["kind"], e["role"], e["message"]["message"]) for e in messages] == [
        ("sent", "customer", "RequestReturn"), ("received", "support", "RequestReturn"),
        ("sent", "support", "Approve"), ("received", "customer", "Approve"),
        ("sent", "customer", "Ship"), ("received", "carrier", "Ship"),
        ("sent", "carrier", "Received"), ("received", "support", "Received"),
        ("sent", "support", "Refund"), ("received", "payments", "Refund"),
        ("sent", "payments", "Refunded"), ("received", "customer", "Refunded"),
    ]
    assert all(set(e) == {"form", "kind", "role", "seed", "message", "envelope"} and e["form"] == FORM for e in messages)
    # The entry of a delivery says where the entry of the send is.
    assert [e["envelope"] for e in messages if e["kind"] == "received"] == [{"sent_at": offset} for offset in range(1, 13, 2)]
    assert messages[0]["envelope"] == {"by": "desk.py"}
    assert messages[2]["message"] == {
        "protocol": refund.content_hash, "message": "Approve", "keys": {"returnId": "R-1"},
        "in": {"item": "Trail Runner shoes, size 44", "reason": "A full size too small"},
        "out": {"decision": "approved", "label": "DHL-RET-R-1"},
    }


def test_host_2_a_role_has_a_record_of_its_own_with_only_its_messages(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = one_return(log, refund, desk)
    found = refund.content_hash
    names = {role: sorted(name for record in host.records(found, role) for cell in record["cells"] for name in cell["messages"]) for role in ROLES}
    assert names == {
        "customer": ["Approve", "Refunded", "RequestReturn", "Ship"],
        "support": ["Approve", "Received", "Refund", "RequestReturn"],
        "carrier": ["Received", "Ship"],
        "payments": ["Refund", "Refunded"],
        "finance": [],
    }
    # The carrier was told the label and the two times, and nothing of the item or the reason.
    (carrier,) = host.records(found, "carrier")
    assert sorted(carrier["cells"][0]["values"]) == ["label", "receivedAt", "shippedAt"]
    # No record of one role says that the return is done; the roles do not all see the end.
    assert [Engine(refund).done(record) for role in ROLES for record in host.records(found, role)] == [True, False, False, False]


def test_host_3_a_host_that_starts_again_has_the_same_records_and_writes_nothing(
    tmp_path: Path, refund: Protocol, desk: ModuleType
) -> None:
    with SqliteLog.create(tmp_path / "log.sqlite") as log:
        before = records(one_return(log, refund, desk), refund)
    with SqliteLog.open(tmp_path / "log.sqlite") as log:
        again = Host(log, all_roles(refund))
        assert records(again, refund) == before
        assert log.end() == 13
        assert again.undelivered == []
        # It goes on: nothing is left to send, and a new return begins.
        assert asked_by(Dispatcher(again, log, desk.actors(refund))) == []
        assert desk.begin(again, refund, 2) == ["R-2"]
        assert log.end() == 15


def test_host_4_a_turn_has_the_templates_and_the_record_of_one_enactment_and_an_opening_begins_one(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = Host(log, all_roles(refund))
    found = refund.content_hash
    assert host.turns(found, "support") == []
    opening = host.opening(found, "customer")
    assert opening is not None and set(opening) == {"protocol", "role", "templates", "record"}
    assert (opening["protocol"], opening["role"]) == (found, "customer")
    assert [template["message"] for template in opening["templates"]] == ["RequestReturn"]
    assert opening["record"] == Engine(refund).initial_record({})
    assert host.opening(found, "carrier") is None
    desk.begin(host, refund, 2)
    turns = host.turns(found, "support")
    assert [[template["message"] for template in turn["templates"]] for turn in turns] == [["Approve", "Reject"], ["Approve", "Reject"]]
    assert [turn["templates"][0]["keys"] for turn in turns] == [{"returnId": "R-1"}, {"returnId": "R-2"}]
    # The record of a turn is the record of the role: what support received, and no more.
    assert [turn["record"] for turn in turns] == host.records(found, "support")
    assert [turn["record"]["entry"] for turn in turns] == [{"returnId": "R-1"}, {"returnId": "R-2"}]
    # A role that began an enactment can begin another.
    again = host.opening(found, "customer")
    assert again is not None and [template["message"] for template in again["templates"]] == ["RequestReturn"]


# -- what submit gives and refuses ---------------------------------------------------


def test_host_5_what_the_engine_does_not_accept_is_an_outcome_and_nothing_is_written(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = Host(log, all_roles(refund))
    found = refund.content_hash
    request = Engine.fill(first(host, found, "customer"), desk.request(1))

    malformed = host.submit("customer", {**request, "out": {"returnId": "R-1"}})
    assert malformed["outcome"]["outcome"] == "malformed" and malformed["offset"] is None and malformed["delivery"] is None
    wrong_type = host.submit("customer", {**request, "out": {**request["out"], "returnId": 7}})
    assert wrong_type["outcome"] == {"outcome": "malformed", "problems": [{"problem": "wrong type", "at": ["out", "returnId"]}]}
    unknown = host.submit("customer", {**request, "message": "Nothing"})
    assert unknown["outcome"] == {"outcome": "malformed", "problems": [{"problem": "unknown message", "at": ["message"]}]}
    assert log.end() == 0

    accepted = host.submit("customer", request)
    assert accepted["delivery"] is not None
    assert (accepted["outcome"]["outcome"], accepted["offset"], accepted["delivery"]["outcome"]) == ("accepted", 1, "accepted")
    assert host.submit("customer", request) == {"outcome": {"outcome": "duplicate"}, "offset": None, "delivery": None}
    # The customer has no label yet: support has not approved.
    early = host.submit("customer", {"protocol": found, "message": "Ship", "keys": {"returnId": "R-1"}, "out": {"shippedAt": "2026-11-04T09:00:00Z"}})
    assert early["outcome"] == {"outcome": "refused", "reasons": [{"parameter": "label", "reason": "unknown"}]}
    assert log.end() == 3


def test_host_6_submit_refuses_a_call_that_is_not_the_roles(log: SqliteLog, refund: Protocol, order: Protocol, desk: ModuleType) -> None:
    host = Host(log, [(refund, "customer"), (refund, "support")])
    found = refund.content_hash
    request = Engine.fill(first(host, found, "customer"), desk.request(1))
    with pytest.raises(ValueError, match="'support' does not send 'RequestReturn'.*'customer' does"):
        host.submit("support", request)
    with pytest.raises(ValueError, match="does not take the role 'carrier'"):
        host.submit("carrier", request)
    with pytest.raises(ValueError, match="does not take the role 'nobody'"):
        host.turns(found, "nobody")
    with pytest.raises(ValueError, match="was not given the protocol"):
        host.submit("customer", {**request, "protocol": order.content_hash})
    with pytest.raises(ValueError, match="was not given the protocol"):
        host.records(order.content_hash, "buyer")
    with pytest.raises(ValueError, match="an object that names its 'protocol' and its 'message'"):
        host.submit("customer", "RequestReturn")
    with pytest.raises(ValueError, match="'nobody' is not a role of protocol 'Refund'"):
        Host(log, [(refund, "nobody")])
    assert log.end() == 0


def test_host_7_an_envelope_is_kept_as_it_is_given_and_one_that_is_not_json_changes_nothing(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = Host(log, [(refund, "customer")])
    found = refund.content_hash
    request = Engine.fill(first(host, found, "customer"), desk.request(1))
    with pytest.raises(ValueError, match="an envelope is an object"):
        host.submit("customer", request, envelope=["by", "me"])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="an entry is a JSON value"):
        host.submit("customer", request, envelope={"receipts": {1, 2}})
    assert log.end() == 0 and host.records(found, "customer") == []

    envelope = {"by": "alice", "receipts": [{"query": "orders of C-7", "offset": 48112, "hash": "sha256:ab12"}]}
    assert host.submit("customer", request, envelope=envelope)["offset"] == 1
    assert values(log)[1]["envelope"] == envelope


# -- two hosts -------------------------------------------------------------------------


def carry(source: SqliteLog, start: int, to: Host, takes: set[str]) -> int:
    """Give *to* each message from offset *start* of *source* that a role
    among *takes* receives.  The offset to go on from."""
    for kept in source.read(start, 1000):
        entry = kept.value
        if entry["kind"] == "sent" and to_role(entry) in takes:
            assert to.receive(entry["message"], envelope={"from": "the other host", "offset": kept.offset})["outcome"]["outcome"] == "accepted"
        start = kept.offset + 1
    return start


def to_role(entry: dict[str, Any]) -> str:
    return {"RequestReturn": "support", "Approve": "customer", "Reject": "customer", "Ship": "carrier", "Received": "support",
            "Refund": "payments", "Escalate": "finance", "Authorize": "payments", "Refunded": "customer"}[entry["message"]["message"]]


def test_host_8_two_hosts_with_a_log_each_have_the_records_that_one_host_has(tmp_path: Path, refund: Protocol, desk: ModuleType) -> None:
    with SqliteLog.create(tmp_path / "one.sqlite") as log:
        one = records(one_return(log, refund, desk), refund)

    front, back = {"customer", "carrier"}, {"support", "payments", "finance"}
    with SqliteLog.create(tmp_path / "front.sqlite") as front_log, SqliteLog.create(tmp_path / "back.sqlite") as back_log:
        front_host = Host(front_log, [(refund, role) for role in sorted(front)])
        back_host = Host(back_log, [(refund, role) for role in sorted(back)])
        actors = desk.actors(refund)
        front_actors = [actor for actor in actors if actor[1] in front]
        back_actors = [actor for actor in actors if actor[1] in back]

        front_dispatcher = Dispatcher(front_host, front_log, front_actors)
        back_dispatcher = Dispatcher(back_host, back_log, back_actors)
        desk.begin(front_host, refund, 1)
        carried_front = carried_back = 0
        for _ in range(50):
            # Each host is asked as its own log says; then what it sent to the other is carried over.
            asked = len(asked_by(front_dispatcher))
            carried_front = carry(front_log, carried_front, back_host, back)
            asked += len(asked_by(back_dispatcher))
            carried_back = carry(back_log, carried_back, front_host, front)
            if asked == 0:
                break

        two = {role: (front_host if role in front else back_host).records(refund.content_hash, role) for role in ROLES}
        assert two == one
        # A message between two roles of one host is delivered there; one to the other host is sent only.
        assert [(e["kind"], e["message"]["message"]) for e in values(front_log) if e["form"] == FORM] == [
            ("sent", "RequestReturn"), ("received", "Approve"), ("sent", "Ship"), ("received", "Ship"), ("sent", "Received"),
            ("received", "Refunded"),
        ]

        # Each message a second time, last first: a duplicate each, and nothing is written.
        ends = (front_log.end(), back_log.end())
        for entry in reversed(values(front_log)):
            if entry["kind"] == "sent" and to_role(entry) in back:
                assert back_host.receive(entry["message"]) == {"outcome": {"outcome": "duplicate"}, "offset": None}
        assert (front_log.end(), back_log.end()) == ends


def test_host_9_a_message_can_arrive_before_the_one_that_it_reads_from(tmp_path: Path, refund: Protocol, desk: ModuleType) -> None:
    with SqliteLog.create(tmp_path / "one.sqlite") as log:
        host = one_return(log, refund, desk)
        in_order = host.records(refund.content_hash, "support")
        to_support = [e["message"] for e in values(log) if e["kind"] == "received" and e["role"] == "support"]
    assert [message["message"] for message in to_support] == ["RequestReturn", "Received"]
    # `Received` reads the time of shipping; here it comes before anything else.  Support sent two
    # messages itself, which this host does not have, so its record has the two that it received.
    with SqliteLog.create(tmp_path / "late.sqlite") as log:
        late = Host(log, [(refund, "support")])
        assert [late.receive(message)["outcome"]["outcome"] for message in reversed(to_support)] == ["accepted", "accepted"]
        (record,) = late.records(refund.content_hash, "support")
    with SqliteLog.create(tmp_path / "early.sqlite") as log:
        early = Host(log, [(refund, "support")])
        assert [early.receive(message)["outcome"]["outcome"] for message in to_support] == ["accepted", "accepted"]
        assert early.records(refund.content_hash, "support") == [record]
    assert record != in_order[0]


def test_host_10_receive_refuses_a_message_for_a_role_that_the_host_does_not_take(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = Host(log, [(refund, "customer")])
    found = refund.content_hash
    request = {"protocol": found, "message": "RequestReturn", "keys": {"returnId": "R-1"}, "in": {}, "out": {k: v for k, v in desk.request(1).items() if k != "returnId"}}
    with pytest.raises(ValueError, match="does not take the role 'support'"):
        host.receive(request)
    unknown = host.receive({**request, "message": "Nothing"})
    assert unknown == {"outcome": {"outcome": "malformed", "problems": [{"problem": "unknown message", "at": ["message"]}]}, "offset": None}
    assert log.end() == 0


# -- starting from a log -------------------------------------------------------------


def test_host_11_a_host_delivers_at_its_start_what_was_sent_and_not_delivered(tmp_path: Path, refund: Protocol, desk: ModuleType) -> None:
    path = tmp_path / "log.sqlite"
    with SqliteLog.create(path) as log:
        alone = Host(log, [(refund, "customer")])
        desk.begin(alone, refund, 1)
        # Support is not a role of this host: the message is sent, and it is not delivered.
        assert [(e["kind"], e["role"]) for e in values(log) if e["form"] == FORM] == [("sent", "customer")]
    with SqliteLog.open(path) as log:
        both = Host(log, [(refund, "customer"), (refund, "support")])
        assert [(e["kind"], e["role"], e["envelope"]) for e in values(log) if e["form"] == FORM] == [("sent", "customer", {"by": "desk.py"}), ("received", "support", {"sent_at": 1})]
        assert [[t["message"] for t in turn["templates"]] for turn in both.turns(refund.content_hash, "support")] == [["Approve", "Reject"]]
    with SqliteLog.open(path) as log:
        Host(log, [(refund, "customer"), (refund, "support")])
        assert log.end() == 3


def test_host_12_a_host_stops_when_another_writer_appends_to_its_log(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = Host(log, [(refund, "customer")])
    found = refund.content_hash
    one = Engine.fill(first(host, found, "customer"), desk.request(1))
    two = Engine.fill(first(host, found, "customer"), desk.request(2))
    assert host.submit("customer", one)["offset"] == 1
    log.append({"written": "by another"})
    with pytest.raises(ConcurrentWriterError, match="went to offset 3.*expected offset 2"):
        host.submit("customer", two)
    # It takes no further call, and the record does not have the message.
    with pytest.raises(ConcurrentWriterError):
        host.submit("customer", two)
    with pytest.raises(ConcurrentWriterError):
        host.receive({"protocol": found, "message": "Approve", "keys": {"returnId": "R-1"}, "in": {}, "out": {}})
    assert len(host.records(found, "customer")) == 1


def test_host_13_a_host_refuses_a_log_that_does_not_fit(tmp_path: Path, refund: Protocol, order: Protocol, desk: ModuleType) -> None:
    path = tmp_path / "log.sqlite"
    with SqliteLog.create(path) as log:
        one_return(log, refund, desk)
        entries = [e for e in values(log) if e["form"] == FORM]
        with pytest.raises(InvalidLogEntryError, match="offset 2 is of the role 'support' of protocol 'Refund', which this host does not take"):
            Host(log, [(refund, "customer")])
        with pytest.raises(InvalidLogEntryError, match="offset 0 is of the protocol sha256:.*which this host was not given"):
            Host(log, [(order, "buyer")])

    def refused(name: str, written: list[Any], match: str) -> None:
        with SqliteLog.create(tmp_path / f"{name}.sqlite") as made:
            for value in written:
                made.append(value)
            with pytest.raises(InvalidLogEntryError, match=match):
                Host(made, all_roles(refund))

    refused("other", [{"written": "by another"}], "offset 0 is not an entry of a host")
    refused("form", [{**entries[0], "form": "host.entry/2"}], "offset 0 has the form 'host.entry/2'")
    refused("kind", [{**entries[0], "kind": "lost"}], "offset 0 has the kind 'lost'")
    refused("role", [{**entries[0], "role": "support"}], "offset 0 says that 'support' sent 'RequestReturn'; that is 'customer'")
    refused("message", [{**entries[0], "message": {**entries[0]["message"], "message": "Nothing"}}], "'Nothing' is not a message of protocol 'Refund'")
    refused("twice", [entries[0], entries[0]], "offset 1: the record of 'customer' does not take it: {'outcome': 'duplicate'}")
    refused("seed", [{**entries[0], "seed": {"extra": 1}}], "offset 0: the seed: not expected at extra")
    # Two values for one parameter: support approved, and the log also says that it rejected.
    reject = {**entries[2], "message": {
        "protocol": refund.content_hash, "message": "Reject", "keys": {"returnId": "R-1"},
        "in": entries[2]["message"]["in"], "out": {"decision": "rejected", "rejection": "worn", "settlement": "none"}}}
    refused("conflict", [entries[0], entries[1], entries[2], reject], "offset 3: the record of 'support' does not take it: {'outcome': 'conflict'")


# -- a protocol with a seed -----------------------------------------------------------


def test_host_14_a_seed_begins_an_enactment_and_is_kept_with_each_entry(tmp_path: Path, order: Protocol) -> None:
    found = order.content_hash
    seed = {"orderId": "O-1", "budget": "50"}
    path = tmp_path / "log.sqlite"
    with SqliteLog.create(path) as log:
        host = Host(log, [(order, "buyer"), (order, "seller")])
        with pytest.raises(InvalidSeed, match="missing at budget; missing at orderId"):
            host.opening(found, "buyer")
        ask = first(host, found, "buyer", seed)
        assert ask == {"protocol": found, "message": "Ask", "keys": {"orderId": "O-1"}, "in": {"budget": "50.00"}, "supply": ["item"]}
        with pytest.raises(InvalidSeed):
            host.submit("buyer", Engine.fill(ask, {"item": "lamp"}))
        # A seed of another enactment: the engine says so.
        other = host.submit("buyer", Engine.fill(ask, {"item": "lamp"}), seed={"orderId": "O-2", "budget": "50"})
        assert other["outcome"] == {"outcome": "refused", "reasons": [{"parameter": "orderId", "reason": "another enactment"}]}

        assert host.submit("buyer", Engine.fill(ask, {"item": "lamp"}), seed=seed)["delivery"] == {
            "outcome": "accepted", "message": "Ask", "keys": {"orderId": "O-1"}, "in": {"budget": "50.00"}, "out": {"item": "lamp"},
        }
        assert [e["seed"] for e in values(log) if e["form"] == FORM] == [{"orderId": "O-1", "budget": "50.00"}] * 2
        # The enactment has begun: nothing opens it again, and the seed is not needed any more.
        assert host.opening(found, "buyer", seed) is None
        (quote,) = host.turns(found, "seller")[0]["templates"]
        assert host.submit("seller", Engine.fill(quote, {"price": "45"}))["outcome"]["outcome"] == "accepted"
        # The same seed again is fine; another value for the budget is not.
        assert host.submit("seller", Engine.fill(quote, {"price": "45"}), seed={"orderId": "O-1", "budget": "50.0"})["outcome"] == {"outcome": "duplicate"}
        with pytest.raises(ValueError, match="another seed"):
            host.submit("seller", Engine.fill(quote, {"price": "45"}), seed={"orderId": "O-1", "budget": "60"})

        second = first(host, found, "buyer", {"orderId": "O-2", "budget": "9.5"})
        assert host.submit("buyer", Engine.fill(second, {"item": "bulb"}), seed={"orderId": "O-2", "budget": "9.5"})["outcome"]["outcome"] == "accepted"
        before = {role: host.records(found, role) for role in ("buyer", "seller")}
        assert [record["seed"] for record in before["seller"]] == [{"orderId": "O-1", "budget": "50.00"}, {"orderId": "O-2", "budget": "9.50"}]
        assert [Engine(order).done(record) for record in before["buyer"]] == [True, False]
    with SqliteLog.open(path) as log:
        again = Host(log, [(order, "buyer"), (order, "seller")])
        assert {role: again.records(found, role) for role in ("buyer", "seller")} == before


def test_host_15_a_message_from_another_host_needs_the_seed_of_its_enactment(tmp_path: Path, order: Protocol) -> None:
    found = order.content_hash
    seed = {"orderId": "O-1", "budget": "50"}
    with SqliteLog.create(tmp_path / "buyer.sqlite") as buyer_log, SqliteLog.create(tmp_path / "seller.sqlite") as seller_log:
        buyer, seller = Host(buyer_log, [(order, "buyer")]), Host(seller_log, [(order, "seller")])
        ask = first(buyer, found, "buyer", seed)
        assert buyer.submit("buyer", Engine.fill(ask, {"item": "lamp"}), seed=seed)["delivery"] is None
        (sent,) = [e for e in values(buyer_log) if e["form"] == FORM]
        with pytest.raises(InvalidSeed):
            seller.receive(sent["message"])
        # `Ask` reads the budget.  With another budget in the seed, it is of another record.
        wrong = seller.receive(sent["message"], seed={"orderId": "O-1", "budget": "60"})
        assert wrong == {"outcome": {"outcome": "refused", "reasons": [{"parameter": "budget", "reason": "another seed"}]}, "offset": None}
        assert seller.receive(sent["message"], seed=sent["seed"])["offset"] == 1
        (quote,) = seller.turns(found, "seller")[0]["templates"]
        assert quote["in"] == {"item": "lamp"}


# -- actors, and threads ----------------------------------------------------------------


def test_host_17_several_threads_can_submit_and_each_message_has_an_offset_of_its_own(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = Host(log, [(refund, "customer"), (refund, "support")])
    found = refund.content_hash
    opening = first(host, found, "customer")
    offsets: list[int] = []

    def begin(numbers: range) -> None:
        for number in numbers:
            result = host.submit("customer", Engine.fill(opening, desk.request(number)))
            offsets.append(result["offset"])  # type: ignore[arg-type]

    threads = [threading.Thread(target=begin, args=(range(start, start + 10),)) for start in (1, 11, 21, 31)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30.0)
    # A send and its delivery are two entries, one after the other (after the initial protocol entry at offset 0).
    assert sorted(offsets) == list(range(1, 81, 2))
    assert [e["kind"] for e in values(log) if e["form"] == FORM] == ["sent", "received"] * 40
    assert len(host.records(found, "support")) == 40
    assert json.dumps(Host(log, [(refund, "customer"), (refund, "support")]).records(found, "support")) == json.dumps(host.records(found, "support"))


PARKED_TURN = {"keys": {"returnId": "R-1"}, "cause": 1, "error": "Down", "why": "not reached", "reason": "exhausted", "attempts": 3}


def test_host_18_a_parked_turn_and_its_release_are_entries_and_a_host_that_starts_again_has_them(
    tmp_path: Path, refund: Protocol, desk: ModuleType
) -> None:
    found = refund.content_hash
    parked: Any = {"protocol": found, "role": "support", **PARKED_TURN}

    def with_(**changes: Any) -> Any:
        return {**parked, **changes}

    with SqliteLog.create(tmp_path / "log.sqlite") as log:
        host = Host(log, all_roles(refund))
        desk.begin(host, refund, 2)
        assert host.parked() == [] and host.release(found, "support", {"returnId": "R-1"}) is None
        assert host.park(parked) == 5 and host.park(with_(keys={"returnId": "R-2"})) == 6
        assert values(log)[5] == {"form": "host.turn/1", "kind": "parked", **parked}
        assert [one["keys"]["returnId"] for one in host.parked()] == ["R-1", "R-2"]
        # A release is an entry too, and it ends the one turn.
        assert host.release(found, "support", {"returnId": "R-2"}) == 7 and host.release(found, "support", {"returnId": "R-2"}) is None
        assert values(log)[7] == {"form": "host.turn/1", "kind": "released", "protocol": found, "role": "support", "keys": {"returnId": "R-2"}}
        assert host.parked() == [parked]
        # A turn of an enactment that the role has no record of is not parked, nor one of a role that the host does not take.
        with pytest.raises(ValueError, match="an enactment that this host has no record of"):
            host.park(with_(keys={"returnId": "R-9"}))
        with pytest.raises(ValueError, match="which this host was not given"):
            host.park(with_(protocol="sha256:0"))
        with pytest.raises(InvalidLogEntryError, match="a parked turn has a cause"):
            host.park(with_(reason="tired"))
        assert log.end() == 8
        records_before = records(host, refund)
    with SqliteLog.open(tmp_path / "log.sqlite") as log:
        again = Host(log, all_roles(refund))
        # The same parked turns, the same records, and nothing written.
        assert again.parked() == [parked] and records(again, refund) == records_before and log.end() == 8
        # A message in the record of the role ends the parked turn, whether the role sends it or receives it: it is a new turn.
        again.park(with_(role="customer"))
        assert [one["role"] for one in again.parked()] == ["support", "customer"]
        (turn,) = [turn for turn in again.turns(found, "support") if turn["record"]["entry"] == {"returnId": "R-1"}]
        again.submit("support", desk.support(turn))
        assert again.parked() == []
    with SqliteLog.open(tmp_path / "log.sqlite") as log:
        assert Host(log, all_roles(refund)).parked() == []


def test_host_19_a_host_refuses_an_entry_of_a_turn_that_does_not_fit(tmp_path: Path, refund: Protocol, desk: ModuleType) -> None:
    found = refund.content_hash
    with SqliteLog.create(tmp_path / "good.sqlite") as log:
        desk.begin(Host(log, all_roles(refund)), refund, 1)
        opening = values(log)
    parked = {"form": "host.turn/1", "kind": "parked", "protocol": found, "role": "support", **PARKED_TURN}
    released = {"form": "host.turn/1", "kind": "released", "protocol": found, "role": "support", "keys": {"returnId": "R-1"}}

    def refused(name: str, more: list[dict[str, Any]], match: str) -> None:
        with SqliteLog.create(tmp_path / f"{name}.sqlite") as log:
            for value in [*opening, *more]:
                log.append(value)
            with pytest.raises(InvalidLogEntryError, match=match):
                Host(log, all_roles(refund))

    refused("kind", [{**parked, "kind": "resting"}], "has the kind 'resting'")
    refused("members", [{**parked, "note": "x"}], "is not an entry of a parked turn")
    refused("protocol", [{**parked, "protocol": "sha256:0"}], "which this host was not given")
    refused("enactment", [{**parked, "keys": {"returnId": "R-9"}}], "an enactment that this host has no record of")
    refused("release", [released], "releases a turn that is not parked")
    # A parked turn and then its release fit.
    with SqliteLog.create(tmp_path / "fits.sqlite") as log:
        for value in [*opening, parked, released]:
            log.append(value)
        assert Host(log, all_roles(refund)).parked() == []
