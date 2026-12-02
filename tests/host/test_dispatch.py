"""Dispatch by the log (``docs/host.md``, DISP-1 to DISP-11)."""

from __future__ import annotations

import itertools
import threading
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from flint.ail import Charters
from flint.document import ProtocolDocument
from flint.engine import Engine
from flint.model.protocol import Protocol

from tinderbox.host import Asked, Dispatcher, Host, Turn
from tinderbox.log import SqliteLog

ROLES = ("customer", "support", "carrier", "payments", "finance")

PING = """
protocol Ping {
  roles { a: Agent; b: Agent; }
  bindings { id: String @key; n: Integer @key; hello: String; note: String; }
  messages {
    a -> b.Open { out id; out hello; }
    a -> b.Ping { in id; out n; out note; }
  }
}
"""


@pytest.fixture(scope="module")
def ping() -> Protocol:
    """A protocol in which a role can always send again: each ``Ping`` is a
    new round, and nothing that the other role says is needed for it."""
    return ProtocolDocument.from_json(Charters().documents(PING)["Ping"]).protocol


def desk_host(log: SqliteLog, refund: Protocol) -> Host:
    return Host(log, [(refund, role) for role in ROLES])


def sent(asked: Asked) -> tuple[int | None, str, str | None]:
    """An ask in short: its cause, the role, and the message that the
    engine accepted."""
    outcome: Any = None if asked["submitted"] is None else asked["submitted"]["outcome"]
    return asked["cause"], asked["role"], None if outcome is None else outcome.get("message", outcome["outcome"])


def entries(log: SqliteLog) -> list[dict[str, Any]]:
    return [kept.value for kept in log.read(0, 10_000)]


def test_disp_1_at_its_start_a_dispatcher_asks_each_role_that_has_a_message_enabled(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = desk_host(log, refund)
    desk.begin(host, refund, 2)
    # Two returns were begun before there was a dispatcher.  Support can answer both.
    dispatcher = Dispatcher(host, log, desk.fillers(refund))
    first = list(itertools.islice(dispatcher.run(), 2))
    assert [sent(asked) for asked in first] == [(None, "support", "Approve"), (None, "support", "Reject")]
    assert [asked["keys"] for asked in first] == [{"returnId": "R-1"}, {"returnId": "R-2"}]
    assert first[0]["protocol"] == refund.content_hash


def test_disp_2_after_that_each_entry_asks_its_role_and_the_message_names_its_cause(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, desk.fillers(refund))
    desk.begin(host, refund, 1)
    asks = list(dispatcher.run())
    # The whole return, from the one message that began it.  Each cause is the entry that the role received.
    assert [sent(asked) for asked in asks] == [
        (1, "support", "Approve"), (3, "customer", "Ship"), (5, "carrier", "Received"), (7, "support", "Refund"),
        (9, "payments", "Refunded"),
    ]
    written = entries(log)
    for asked in asks:
        cause = written[asked["cause"]]  # type: ignore[index]
        assert (cause["kind"], cause["role"]) == ("received", asked["role"])
        assert asked["submitted"] is not None and asked["submitted"]["offset"] is not None
        assert written[asked["submitted"]["offset"]]["envelope"] == {"cause": asked["cause"]}
    assert list(dispatcher.run()) == []
    assert Engine(refund).done(desk.whole(refund, log)["R-1"])


def test_disp_3_a_filler_that_gives_nothing_is_asked_once_for_each_change_of_its_record(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    seen: list[list[str]] = []

    def watcher(turn: Turn) -> None:
        seen.append([template["message"] for template in turn["templates"]])

    fillers = [(refund, "customer", watcher)] + [filler for filler in desk.fillers(refund) if filler[1] != "customer"]
    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, fillers)
    desk.begin(host, refund, 1)
    asks = list(dispatcher.run())
    # Support approved; the customer can ship, was asked once, and sent nothing.  The log ends there.
    assert [sent(asked) for asked in asks] == [(1, "support", "Approve"), (3, "customer", None)]
    assert seen == [["Ship"]]
    assert list(dispatcher.run()) == [] and list(dispatcher.run()) == []
    assert seen == [["Ship"]]


def test_disp_4_a_role_with_no_filler_is_not_asked_and_what_is_submitted_for_it_is_an_entry_like_any_other(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, [filler for filler in desk.fillers(refund) if filler[1] != "support"])
    desk.begin(host, refund, 1)
    assert list(dispatcher.run()) == []
    # A person decides for support, by another way than the dispatcher.
    (turn,) = host.turns(refund.content_hash, "support")
    host.submit("support", Engine.fill(turn["templates"][0], {"decision": "approved", "label": "L-1"}), envelope={"by": "a person"})
    assert [sent(asked) for asked in dispatcher.run()] == [(3, "customer", "Ship"), (5, "carrier", "Received")]
    assert [[t["message"] for t in turn["templates"]] for turn in host.turns(refund.content_hash, "support")] == [["Escalate", "Refund"]]


def test_disp_5_dispatch_does_not_begin_an_enactment(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    asked: list[Turn] = []

    def customer(turn: Turn) -> None:
        asked.append(turn)

    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, [(refund, "customer", customer)])
    # The customer can begin a return at any time.  That is not a turn that a dispatcher gives.
    assert host.opening(refund.content_hash, "customer") is not None
    assert list(dispatcher.run()) == [] and asked == [] and log.end() == 0


def pinger(turn: Turn) -> Any:
    """Sends the next ping, numbered by the pings that its record has."""
    rounds = sum(1 for cell in turn["record"]["cells"] if "n" in cell["keys"])
    template = next(template for template in turn["templates"] if template["message"] == "Ping")
    return Engine.fill(template, {"n": rounds + 1, "note": f"ping {rounds + 1}"})


def test_disp_6_a_role_that_can_send_again_after_its_own_message_is_asked_again(log: SqliteLog, ping: Protocol) -> None:
    found = ping.content_hash
    host = Host(log, [(ping, "a"), (ping, "b")])
    dispatcher = Dispatcher(host, log, [(ping, "a", pinger)])
    opening = host.opening(found, "a")
    assert opening is not None
    host.submit("a", Engine.fill(opening["templates"][0], {"id": "p-1", "hello": "hello"}))
    # Each ping is caused by the entry of the one before: the role's own message changed its record.
    asks = list(itertools.islice(dispatcher.run(), 5))
    assert [sent(asked) for asked in asks] == [(0, "a", "Ping"), (2, "a", "Ping"), (4, "a", "Ping"), (6, "a", "Ping"), (8, "a", "Ping")]
    assert [e["message"]["keys"]["n"] for e in entries(log) if e["kind"] == "sent" and e["message"]["message"] == "Ping"] == [1, 2, 3, 4, 5]
    # It does not stop by itself: the protocol lets the role send, so it is asked.  Three more.
    assert [asked["cause"] for asked in itertools.islice(dispatcher.run(), 3)] == [10, 12, 14]
    assert log.end() == 18


def test_disp_7_a_new_dispatcher_on_the_same_log_goes_on(tmp_path: Path, refund: Protocol, desk: ModuleType) -> None:
    path = tmp_path / "log.sqlite"
    with SqliteLog.create(path) as log:
        host = desk_host(log, refund)
        dispatcher = Dispatcher(host, log, desk.fillers(refund))
        desk.begin(host, refund, 2)
        assert [sent(asked) for asked in itertools.islice(dispatcher.run(), 2)] == [(1, "support", "Approve"), (3, "support", "Reject")]
        # The process ends here, with the customer of R-1 not yet asked to ship.
    with SqliteLog.open(path) as log:
        host = desk_host(log, refund)
        again = Dispatcher(host, log, desk.fillers(refund))
        assert [sent(asked) for asked in again.run()] == [
            (None, "customer", "Ship"), (9, "carrier", "Received"), (11, "support", "Refund"), (13, "payments", "Refunded"),
        ]
        messages = [(e["message"]["keys"]["returnId"], e["message"]["message"]) for e in entries(log) if e["kind"] == "sent"]
        assert len(messages) == len(set(messages)) == 8
        engine = Engine(refund)
        assert all(engine.done(record) for record in desk.whole(refund, log).values())


def test_disp_8_what_the_engine_does_not_accept_is_reported_and_the_filler_is_not_asked_again(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    calls = 0

    def careless(turn: Turn) -> Any:
        nonlocal calls
        calls += 1
        return Engine.fill(turn["templates"][0], {"decision": 7, "label": "L-1"})

    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, [(refund, "support", careless)])
    desk.begin(host, refund, 1)
    (asked,) = dispatcher.run()
    assert asked["submitted"] == {
        "outcome": {"outcome": "malformed", "problems": [{"problem": "wrong type", "at": ["out", "decision"]}]}, "offset": None, "delivery": None,
    }
    # Nothing was written, so no record changed, so nobody is asked.
    assert list(dispatcher.run()) == [] and calls == 1 and log.end() == 2


def test_disp_9_a_filler_is_given_for_a_role_that_the_host_takes_and_once(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = Host(log, [(refund, "customer"), (refund, "support")])
    support = next(filler for filler in desk.fillers(refund) if filler[1] == "support")
    with pytest.raises(ValueError, match="does not take the role 'carrier'"):
        Dispatcher(host, log, [(refund, "carrier", lambda turn: None)])
    with pytest.raises(ValueError, match="'support' of protocol 'Refund' has two fillers"):
        Dispatcher(host, log, [support, support])
    with pytest.raises(ValueError, match="the filler of 'support' of protocol 'Refund' is not a function"):
        Dispatcher(host, log, [(refund, "support", "approve everything")])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="a filler is given for a protocol"):
        Dispatcher(host, log, [("Refund", "support", support[2])])  # type: ignore[list-item]


def test_disp_10_a_dispatcher_that_waits_is_woken_by_an_entry(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, desk.fillers(refund))
    # Nothing is in the log.  A return is begun a moment later, from another thread.
    timer = threading.Timer(0.2, desk.begin, args=(host, refund, 1))
    timer.start()
    try:
        asks = list(dispatcher.run(idle=1.0))
    finally:
        timer.join(10.0)
    assert [sent(asked)[2] for asked in asks] == ["Approve", "Ship", "Received", "Refund", "Refunded"]


def test_disp_11_two_returns_at_once_each_go_to_their_end(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, desk.fillers(refund))
    desk.begin(host, refund, 3)
    asks = list(dispatcher.run())
    by_return: dict[str, list[str | None]] = {}
    for asked in asks:
        by_return.setdefault(asked["keys"]["returnId"], []).append(sent(asked)[2])
    assert by_return == {
        "R-1": ["Approve", "Ship", "Received", "Refund", "Refunded"],
        "R-2": ["Reject"],
        "R-3": ["Approve", "Ship", "Received", "Refund", "Refunded"],
    }
    # Each ask was for the enactment of the entry that caused it.
    written = entries(log)
    assert all(written[asked["cause"]]["message"]["keys"]["returnId"] == asked["keys"]["returnId"] for asked in asks)  # type: ignore[index]


def test_disp_12_a_filler_is_asked_once_for_a_record_that_two_entries_made(tmp_path: Path, refund: Protocol, desk: ModuleType) -> None:
    with SqliteLog.create(tmp_path / "one.sqlite") as log:
        host = desk_host(log, refund)
        dispatcher = Dispatcher(host, log, desk.fillers(refund))
        desk.begin(host, refund, 1)
        list(dispatcher.run())
        to_support = [e["message"] for e in entries(log) if e["kind"] == "received" and e["role"] == "support"]
    seen: list[list[str]] = []

    def watcher(turn: Turn) -> None:
        seen.append(sorted(name for cell in turn["record"]["cells"] for name in cell["messages"]))

    with SqliteLog.create(tmp_path / "back.sqlite") as log:
        back = Host(log, [(refund, "support")])
        dispatcher = Dispatcher(back, log, [(refund, "support", watcher)])
        # Two messages for support arrive from another host before the dispatcher runs.
        assert [back.receive(message)["offset"] for message in to_support] == [0, 1]
        asks = list(dispatcher.run())
    # At the first entry the record has both messages already.  The second entry asks nobody again.
    assert [asked["cause"] for asked in asks] == [0]
    assert seen == [["Received", "RequestReturn"]]
