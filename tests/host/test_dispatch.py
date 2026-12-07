"""Dispatch by the log (``docs/host.md``, DISP-1 to DISP-30)."""

from __future__ import annotations

import asyncio
import threading
import time
from contextlib import aclosing
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from charter.ail import Charters
from charter.protocol import ProtocolDocument
from charter.engine import Engine
from charter.model.protocol import Protocol

from tinderbox.host import Dispatcher, DispatchResult, Host, Parked, PendingDispatch, RetryPolicy, Turn
from tinderbox.log import SqliteLog

# Each test runs with its hosts on the rows in memory, and again with them on a state in a SQLite file.
pytestmark = pytest.mark.usefixtures("on_each_state")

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


async def asked_by(dispatcher: Dispatcher, limit: int | None = None, *, idle: float | None = 0.0) -> list[DispatchResult]:
    """What *dispatcher* asks when it runs: each ask to the end of the log,
    or the first *limit* of them."""
    found: list[DispatchResult] = []
    async with aclosing(dispatcher.run(idle=idle)) as run:
        async for asked in run:
            found.append(asked)
            if len(found) == limit:
                break
    return found


def desk_host(log: SqliteLog, refund: Protocol) -> Host:
    return Host(log, [(refund, role) for role in ROLES])


def sent(asked: DispatchResult) -> tuple[int | None, str, str | None]:
    """An ask in short: its cause, the role, and the message that the
    engine accepted."""
    outcome: Any = None if asked["submitted"] is None else asked["submitted"]["outcome"]
    return asked["cause"], asked["role"], None if outcome is None else outcome.get("message", outcome["outcome"])


def entries(log: SqliteLog) -> list[dict[str, Any]]:
    return [kept.value for kept in log.read(0, 10_000)]


async def test_disp_1_at_its_start_a_dispatcher_asks_each_role_that_has_a_message_enabled(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = desk_host(log, refund)
    desk.begin(host, refund, 2)
    # Two returns were begun before there was a dispatcher.  Support can answer both.
    dispatcher = Dispatcher(host, log, desk.actors(refund))
    first = await asked_by(dispatcher, 2)
    assert [sent(asked) for asked in first] == [(None, "support", "Approve"), (None, "support", "Reject")]
    assert [asked["keys"] for asked in first] == [{"returnId": "R-1"}, {"returnId": "R-2"}]
    assert first[0]["protocol"] == refund.content_hash


async def test_disp_2_after_that_each_entry_asks_its_role_and_the_message_names_its_cause(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, desk.actors(refund))
    desk.begin(host, refund, 1)
    asks = await asked_by(dispatcher)
    # The whole return, from the one message that began it.  Each cause is the entry that the role received.
    assert [sent(asked) for asked in asks] == [
        (2, "support", "Approve"), (4, "customer", "Ship"), (6, "carrier", "Received"), (8, "support", "Refund"),
        (10, "payments", "Refunded"),
    ]
    written = entries(log)
    for asked in asks:
        cause = written[asked["cause"]]  # type: ignore[index]
        assert (cause["kind"], cause["role"]) == ("received", asked["role"])
        assert asked["submitted"] is not None and asked["submitted"]["offset"] is not None
        assert written[asked["submitted"]["offset"]]["envelope"] == {"cause": asked["cause"]}
    assert await asked_by(dispatcher) == []
    assert Engine(refund).done(desk.whole(refund, log)["R-1"])


async def test_disp_3_a_actor_that_gives_nothing_is_asked_once_for_each_change_of_its_record(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    seen: list[list[str]] = []

    def watcher(turn: Turn) -> None:
        seen.append([template["message"] for template in turn["templates"]])

    actors = [(refund, "customer", watcher)] + [actor for actor in desk.actors(refund) if actor[1] != "customer"]
    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, actors)
    desk.begin(host, refund, 1)
    asks = await asked_by(dispatcher)
    # Support approved; the customer can ship, was asked once, and sent nothing.  The log ends there.
    assert [sent(asked) for asked in asks] == [(2, "support", "Approve"), (4, "customer", None)]
    assert seen == [["Ship"]]
    assert await asked_by(dispatcher) == [] and await asked_by(dispatcher) == []
    assert seen == [["Ship"]]


async def test_disp_4_a_role_with_no_actor_is_not_asked_and_what_is_submitted_for_it_is_an_entry_like_any_other(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, [actor for actor in desk.actors(refund) if actor[1] != "support"])
    desk.begin(host, refund, 1)
    assert await asked_by(dispatcher) == []
    # A person decides for support, by another way than the dispatcher.
    (turn,) = host.turns(refund.content_hash, "support")
    host.submit("support", Engine.fill(turn["templates"][0], {"decision": "approved", "label": "L-1"}), envelope={"by": "a person"})
    assert [sent(asked) for asked in await asked_by(dispatcher)] == [(4, "customer", "Ship"), (6, "carrier", "Received")]
    assert [[t["message"] for t in turn["templates"]] for turn in host.turns(refund.content_hash, "support")] == [["Escalate", "Refund"]]


async def test_disp_5_dispatch_does_not_begin_an_enactment(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    asked: list[Turn] = []

    def customer(turn: Turn) -> None:
        asked.append(turn)

    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, [(refund, "customer", customer)])
    # The customer can begin a return at any time.  That is not a turn that a dispatcher gives.
    assert host.opening(refund.content_hash, "customer") is not None
    assert await asked_by(dispatcher) == [] and asked == [] and log.end() == 0


def pinger(turn: Turn) -> Any:
    """Sends the next ping, numbered by the pings that its record has."""
    rounds = sum(1 for cell in turn["record"]["cells"] if "n" in cell["keys"])
    template = next(template for template in turn["templates"] if template["message"] == "Ping")
    return Engine.fill(template, {"n": rounds + 1, "note": f"ping {rounds + 1}"})


async def test_disp_6_a_role_that_can_send_again_after_its_own_message_is_asked_again(log: SqliteLog, ping: Protocol) -> None:
    found = ping.content_hash
    host = Host(log, [(ping, "a"), (ping, "b")])
    dispatcher = Dispatcher(host, log, [(ping, "a", pinger)])
    opening = host.opening(found, "a")
    assert opening is not None
    host.submit("a", Engine.fill(opening["templates"][0], {"id": "p-1", "hello": "hello"}))
    # Each ping is caused by the entry of the one before: the role's own message changed its record.
    asks = await asked_by(dispatcher, 5)
    assert [sent(asked) for asked in asks] == [(1, "a", "Ping"), (3, "a", "Ping"), (5, "a", "Ping"), (7, "a", "Ping"), (9, "a", "Ping")]
    assert [e["message"]["keys"]["n"] for e in entries(log) if e["kind"] == "sent" and e["message"]["message"] == "Ping"] == [1, 2, 3, 4, 5]
    # It does not stop by itself: the protocol lets the role send, so it is asked.  Three more.
    assert [asked["cause"] for asked in await asked_by(dispatcher, 3)] == [11, 13, 15]
    assert log.end() == 19


async def test_disp_7_a_new_dispatcher_on_the_same_log_goes_on(tmp_path: Path, refund: Protocol, desk: ModuleType) -> None:
    path = tmp_path / "log.sqlite"
    with SqliteLog.create(path) as log:
        host = desk_host(log, refund)
        dispatcher = Dispatcher(host, log, desk.actors(refund))
        desk.begin(host, refund, 2)
        assert [sent(asked) for asked in await asked_by(dispatcher, 2)] == [(2, "support", "Approve"), (4, "support", "Reject")]
        # The process ends here, with the customer of R-1 not yet asked to ship.
    with SqliteLog.open(path) as log:
        host = desk_host(log, refund)
        again = Dispatcher(host, log, desk.actors(refund))
        assert [sent(asked) for asked in await asked_by(again)] == [
            (None, "customer", "Ship"), (10, "carrier", "Received"), (12, "support", "Refund"), (14, "payments", "Refunded"),
        ]
        messages = [(e["message"]["keys"]["returnId"], e["message"]["message"]) for e in entries(log) if e["kind"] == "sent"]
        assert len(messages) == len(set(messages)) == 8
        engine = Engine(refund)
        assert all(engine.done(record) for record in desk.whole(refund, log).values())


async def test_disp_8_what_the_engine_does_not_accept_is_reported_and_the_actor_is_not_asked_again(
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
    (asked,) = await asked_by(dispatcher)
    assert asked["submitted"] == {
        "outcome": {"outcome": "malformed", "problems": [{"problem": "wrong type", "at": ["out", "decision"]}]}, "offset": None, "delivery": None,
    }
    # Nothing was written, so no record changed, so nobody is asked.
    assert await asked_by(dispatcher) == [] and calls == 1 and log.end() == 3


async def test_disp_9_a_actor_is_given_for_a_role_that_the_host_takes_and_once(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = Host(log, [(refund, "customer"), (refund, "support")])
    support = next(actor for actor in desk.actors(refund) if actor[1] == "support")
    with pytest.raises(ValueError, match="does not take the role 'carrier'"):
        Dispatcher(host, log, [(refund, "carrier", lambda turn: None)])
    with pytest.raises(ValueError, match="'support' of protocol 'Refund' has two actors"):
        Dispatcher(host, log, [support, support])
    with pytest.raises(ValueError, match="the actor of 'support' of protocol 'Refund' is not a function"):
        Dispatcher(host, log, [(refund, "support", "approve everything")])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="an actor is given for a protocol"):
        Dispatcher(host, log, [("Refund", "support", support[2])])  # type: ignore[list-item]


async def test_disp_10_a_dispatcher_that_waits_is_woken_by_an_entry(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, desk.actors(refund))
    # Nothing is in the log.  A return is begun a moment later, from another thread.
    timer = threading.Timer(0.2, desk.begin, args=(host, refund, 1))
    timer.start()
    try:
        asks = await asked_by(dispatcher, idle=1.0)
    finally:
        timer.join(10.0)
    assert [sent(asked)[2] for asked in asks] == ["Approve", "Ship", "Received", "Refund", "Refunded"]


async def test_disp_11_two_returns_at_once_each_go_to_their_end(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = desk_host(log, refund)
    dispatcher = Dispatcher(host, log, desk.actors(refund))
    desk.begin(host, refund, 3)
    asks = await asked_by(dispatcher)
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


async def test_disp_12_a_actor_is_asked_once_for_a_record_that_two_entries_made(tmp_path: Path, refund: Protocol, desk: ModuleType) -> None:
    with SqliteLog.create(tmp_path / "one.sqlite") as log:
        host = desk_host(log, refund)
        dispatcher = Dispatcher(host, log, desk.actors(refund))
        desk.begin(host, refund, 1)
        await asked_by(dispatcher)
        to_support = [e["message"] for e in entries(log) if e["kind"] == "received" and e["role"] == "support"]
    seen: list[list[str]] = []

    def watcher(turn: Turn) -> None:
        seen.append(sorted(name for cell in turn["record"]["cells"] for name in cell["messages"]))

    with SqliteLog.create(tmp_path / "back.sqlite") as log:
        back = Host(log, [(refund, "support")])
        dispatcher = Dispatcher(back, log, [(refund, "support", watcher)])
        # Two messages for support arrive from another host before the dispatcher runs.
        assert [back.receive(message)["offset"] for message in to_support] == [1, 2]
        asks = await asked_by(dispatcher)
    # At the first entry the record has both messages already.  The second entry asks nobody again.
    assert [asked["cause"] for asked in asks] == [1]
    assert seen == [["Received", "RequestReturn"]]


class Down(Exception):
    """The error by which an actor of these tests says that its turn failed for now."""


class Refused(Down):
    """The error by which an actor says that its turn cannot go well until somebody changes something."""


QUICK = RetryPolicy(transient=(Down,), permanent=(Refused,), attempts=3, delay=0.01, factor=2.0, max_delay=1.0)
"""A policy for the tests: three asks, with waits of a hundredth of a second and of two."""


def failing(desk: ModuleType, errors: list[Exception]) -> tuple[Any, list[float]]:
    """An actor of support that raises the next of *errors* while there is
    one, and then answers as ``desk.py`` does; and the time of each ask."""
    times: list[float] = []

    def support(turn: Turn) -> Any:
        times.append(time.monotonic())
        if len(errors) > 0:
            raise errors.pop(0)
        return desk.support(turn)

    return support, times


def desk_dispatcher(host: Host, log: SqliteLog, refund: Protocol, desk: ModuleType, support: Any, **more: Any) -> Dispatcher:
    others = [actor for actor in desk.actors(refund) if actor[1] != "support"]
    return Dispatcher(host, log, [*others, (refund, "support", support)], **more)


async def test_disp_13_an_error_that_the_policy_does_not_name_comes_out_of_run_and_a_second_run_goes_on(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = desk_host(log, refund)
    support, _ = failing(desk, [Down("the model was not reached")])
    careless = desk_dispatcher(host, log, refund, desk, support)
    desk.begin(host, refund, 1)
    with pytest.raises(Down):
        await asked_by(careless)
    assert await asked_by(careless) == [] and careless.parked() == [] and log.end() == 3


async def test_disp_14_a_actor_is_a_coroutine_function_or_a_plain_one(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    waited = 0

    async def support(turn: Turn) -> Any:
        nonlocal waited
        await asyncio.sleep(0)
        waited += 1
        return desk.support(turn)

    host = desk_host(log, refund)
    others = [actor for actor in desk.actors(refund) if actor[1] != "support"]
    dispatcher = Dispatcher(host, log, [*others, (refund, "support", support)])
    desk.begin(host, refund, 1)
    asks = await asked_by(dispatcher)
    assert [sent(asked)[1:] for asked in asks if asked["submitted"] is not None] == [
        ("support", "Approve"), ("customer", "Ship"), ("carrier", "Received"), ("support", "Refund"), ("payments", "Refunded"),
    ]
    assert waited == 2 and Engine(refund).done(desk.whole(refund, log)["R-1"])


async def test_disp_15_a_transient_failure_is_asked_again_under_the_policy_later_each_time(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = desk_host(log, refund)
    support, times = failing(desk, [Down("not reached"), Down("still not reached")])
    dispatcher = desk_dispatcher(host, log, refund, desk, support, policy=QUICK)
    desk.begin(host, refund, 1)
    asks = await asked_by(dispatcher)
    first, second, third = asks[:3]
    assert first["failed"] == {"error": "Down", "why": "not reached", "kind": "transient", "retry_after": 0.01}
    assert second["failed"] == {"error": "Down", "why": "still not reached", "kind": "transient", "retry_after": 0.02}
    assert [asked["attempt"] for asked in (first, second, third)] == [1, 2, 3] and third["failed"] is None
    # Each ask is of the same turn, with the same cause, and each wait is as long as the policy says or longer.
    assert {(asked["cause"], asked["role"], asked["keys"]["returnId"]) for asked in (first, second, third)} == {(2, "support", "R-1")}
    assert times[1] - times[0] >= 0.01 and times[2] - times[1] >= 0.02
    # The message that came at the third ask says so, and the return goes to its end: run did not end while a turn waited.
    assert third["submitted"] is not None and third["submitted"]["offset"] is not None
    assert entries(log)[third["submitted"]["offset"]]["envelope"] == {"cause": 2, "attempt": 3}
    assert Engine(refund).done(desk.whole(refund, log)["R-1"]) and dispatcher.parked() == []


async def test_disp_16_a_transient_failure_that_the_policy_gives_up_is_parked_and_the_operator_is_told(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = desk_host(log, refund)
    told: list[Any] = []
    support, times = failing(desk, [Down(f"not reached, {number}") for number in range(1, 10)])
    dispatcher = desk_dispatcher(host, log, refund, desk, support, policy=QUICK, escalate=told.append)
    desk.begin(host, refund, 1)
    asks = await asked_by(dispatcher)
    # Three asks, as the policy says, and no fourth.
    assert [(asked["attempt"], asked["failed"]["retry_after"]) for asked in asks if asked["failed"] is not None] == [(1, 0.01), (2, 0.02), (3, None)]
    assert len(times) == 3
    parked = {"protocol": refund.content_hash, "role": "support", "keys": {"returnId": "R-1"}, "cause": 2,
              "error": "Down", "why": "not reached, 3", "reason": "exhausted", "attempts": 3}  # fmt: skip
    assert told == [parked] and dispatcher.parked() == [parked]
    # That the turn is parked is an entry in the log, after the opening, and the host wrote it.
    assert entries(log)[3] == {"form": "host.turn/1", "kind": "parked", **parked} and log.end() == 4
    # A parked turn is not asked again by this dispatcher.
    assert await asked_by(dispatcher) == [] and len(times) == 3


async def test_disp_17_a_permanent_failure_is_parked_at_once_and_the_permanent_classes_are_asked_first(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = desk_host(log, refund)
    told: list[Any] = []

    async def tell(parked: Any) -> None:
        told.append(parked)

    # ``Refused`` is a subclass of ``Down``, which is transient: it is permanent all the same.
    support, times = failing(desk, [Refused("the key is not taken")])
    dispatcher = desk_dispatcher(host, log, refund, desk, support, policy=QUICK, escalate=tell)
    desk.begin(host, refund, 1)
    (asked,) = await asked_by(dispatcher)
    assert asked["failed"] == {"error": "Refused", "why": "the key is not taken", "kind": "permanent", "retry_after": None}
    assert len(times) == 1 and [(one["reason"], one["attempts"]) for one in told] == [("permanent", 1)]

    # A second dispatcher on the same host, and the operator releases the turn before it runs: it has nothing to tell.
    heard: list[Any] = []
    later = desk_dispatcher(host, log, refund, desk, support, policy=QUICK, escalate=heard.append)
    assert later.release(refund.content_hash, "support", {"returnId": "R-1"})
    asks = await asked_by(later)
    assert heard == [] and asks[0]["failed"] is None and Engine(refund).done(desk.whole(refund, log)["R-1"])


async def test_disp_18_the_operator_releases_a_parked_turn_and_it_is_asked_as_one_that_did_not_fail(
    log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    host = desk_host(log, refund)
    support, _ = failing(desk, [Refused("the key is not taken")])
    dispatcher = desk_dispatcher(host, log, refund, desk, support, policy=QUICK)
    desk.begin(host, refund, 1)
    await asked_by(dispatcher)
    found = refund.content_hash
    assert not dispatcher.release(found, "support", {"returnId": "R-2"}) and not dispatcher.release(found, "customer", {"returnId": "R-1"})
    # The operator has changed what was wrong, and releases the turn.
    assert dispatcher.release(found, "support", {"returnId": "R-1"}) and dispatcher.parked() == []
    assert entries(log)[4] == {"form": "host.turn/1", "kind": "released", "protocol": found, "role": "support", "keys": {"returnId": "R-1"}}
    asks = await asked_by(dispatcher)
    assert (asks[0]["role"], asks[0]["cause"], asks[0]["attempt"], asks[0]["failed"]) == ("support", None, 1, None)
    assert Engine(refund).done(desk.whole(refund, log)["R-1"])


async def test_disp_19_a_parked_turn_stays_parked_for_a_new_host_and_a_new_dispatcher_and_the_operator_is_told_again(
    tmp_path: Path, refund: Protocol, desk: ModuleType
) -> None:
    found = refund.content_hash
    with SqliteLog.create(tmp_path / "log.sqlite") as log:
        host = desk_host(log, refund)
        support, _ = failing(desk, [Refused("the key is not taken")])
        dispatcher = desk_dispatcher(host, log, refund, desk, support, policy=QUICK)
        desk.begin(host, refund, 2)
        await asked_by(dispatcher)
        (parked,) = dispatcher.parked()
        assert (parked["keys"], parked["reason"]) == ({"returnId": "R-1"}, "permanent")
    # Another process: a new host on the same log, and a new dispatcher.
    with SqliteLog.open(tmp_path / "log.sqlite") as log:
        host = desk_host(log, refund)
        assert host.parked() == [parked]
        told: list[Any] = []
        support, times = failing(desk, [])
        again = desk_dispatcher(host, log, refund, desk, support, policy=QUICK, escalate=told.append)
        # The parked turn is not asked, and the operator is told of it again.  Nothing else is left to ask.
        assert await asked_by(again) == [] and times == [] and told == [parked]
        assert await asked_by(again) == [] and told == [parked]
        # The operator releases it, and the return goes to its end.
        assert again.release(found, "support", {"returnId": "R-1"})
        asks = await asked_by(again)
        assert (asks[0]["role"], asks[0]["attempt"], asks[0]["failed"]) == ("support", 1, None)
        records = desk.whole(refund, log)
        assert all(Engine(refund).done(record) for record in records.values()) and sorted(records) == ["R-1", "R-2"]
    # And a third process finds nothing parked.
    with SqliteLog.open(tmp_path / "log.sqlite") as log:
        assert desk_host(log, refund).parked() == []


async def test_disp_20_a_change_of_the_record_is_a_new_turn_and_what_failed_before_is_not_counted(log: SqliteLog, ping: Protocol) -> None:
    # In ``Ping`` the record of ``a`` changes with each of its own messages.  A turn fails twice and goes
    # well at the third ask; the next turn, of the changed record, begins at 1 again.
    host = Host(log, [(ping, "a"), (ping, "b")])
    errors: list[Exception] = [Down("1"), Down("2")]
    sent_notes = 0

    def a(turn: Turn) -> Any:
        nonlocal sent_notes
        if len(errors) > 0:
            raise errors.pop(0)
        sent_notes += 1
        template = next(template for template in turn["templates"] if template["message"] == "Ping")
        return Engine.fill(template, {"n": sent_notes, "note": "again"})

    dispatcher = Dispatcher(host, log, [(ping, "a", a)], policy=QUICK)
    opening = host.opening(ping.content_hash, "a")
    assert opening is not None
    host.submit("a", Engine.fill(opening["templates"][0], {"id": "p-1", "hello": "hello"}))
    asks = await asked_by(dispatcher, 5)
    assert [asked["attempt"] for asked in asks] == [1, 2, 3, 1, 1]
    assert [asked["failed"] is None for asked in asks] == [False, False, True, True, True]

    # A policy that is not one is an error.
    with pytest.raises(ValueError, match="once or more"):
        RetryPolicy(attempts=0)
    with pytest.raises(ValueError, match="max_delay no shorter than the delay"):
        RetryPolicy(delay=5.0, max_delay=1.0)
    assert [RetryPolicy(delay=1.0, factor=2.0, max_delay=5.0).wait(attempt) for attempt in (1, 2, 3, 4)] == [1.0, 2.0, 4.0, 5.0]


async def test_disp_21_a_turn_that_waits_to_be_asked_again_is_dropped_when_its_record_changes(log: SqliteLog, ping: Protocol) -> None:
    host = Host(log, [(ping, "a"), (ping, "b")])
    asked_with: list[int] = []

    def a(turn: Turn) -> Any:
        asked_with.append(len(turn["record"]["cells"]))
        if len(asked_with) == 1:
            raise Down("not reached")
        return None

    # The second ask would come after half a minute.
    dispatcher = Dispatcher(host, log, [(ping, "a", a)], policy=RetryPolicy(transient=(Down,), attempts=3, delay=30.0, max_delay=30.0))
    opening = host.opening(ping.content_hash, "a")
    assert opening is not None
    host.submit("a", Engine.fill(opening["templates"][0], {"id": "p-1", "hello": "hello"}))
    (failed,) = await asked_by(dispatcher, 1)
    assert failed["failed"] is not None and failed["failed"]["retry_after"] == 30.0

    # Somebody else sends for the role, so its record changes.  The role is asked for the new record, as a turn
    # that did not fail, and the run ends: nothing waits for the half minute.
    (turn,) = host.turns(ping.content_hash, "a")
    template = next(template for template in turn["templates"] if template["message"] == "Ping")
    assert host.submit("a", Engine.fill(template, {"n": 1, "note": "by hand"}))["outcome"]["outcome"] == "accepted"
    (again,) = await asyncio.wait_for(asked_by(dispatcher), 5.0)
    assert (again["attempt"], again["failed"], again["submitted"]) == (1, None, None)
    assert len(asked_with) == 2 and asked_with[1] > asked_with[0]


async def test_disp_22_a_parked_turn_is_a_new_turn_when_its_record_changes(tmp_path: Path, ping: Protocol) -> None:
    def a(turn: Turn) -> Any:
        if len(turn["record"]["cells"]) == 1:
            raise Refused("refused")
        return None

    with SqliteLog.create(tmp_path / "log.sqlite") as log:
        host = Host(log, [(ping, "a"), (ping, "b")])
        dispatcher = Dispatcher(host, log, [(ping, "a", a)], policy=QUICK)
        opening = host.opening(ping.content_hash, "a")
        assert opening is not None
        host.submit("a", Engine.fill(opening["templates"][0], {"id": "p-1", "hello": "hello"}))
        await asked_by(dispatcher)
        assert len(host.parked()) == 1
        # Somebody else sends for the role.  Its record changes, so the turn is not parked any more, and the role is asked.
        (turn,) = host.turns(ping.content_hash, "a")
        template = next(template for template in turn["templates"] if template["message"] == "Ping")
        host.submit("a", Engine.fill(template, {"n": 1, "note": "by hand"}))
        assert host.parked() == []
        (asked,) = await asked_by(dispatcher)
        assert (asked["attempt"], asked["failed"]) == (1, None)
    # A host that reads the log again comes to the same: the message after the parked entry ends it.
    with SqliteLog.open(tmp_path / "log.sqlite") as log:
        assert Host(log, [(ping, "a"), (ping, "b")]).parked() == []


async def test_disp_24_a_role_is_given_its_actor_and_loses_it_while_the_dispatcher_runs(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = desk_host(log, refund)
    actors = {role: actor for _, role, actor in desk.actors(refund)}
    dispatcher = Dispatcher(host, log, [(refund, role, actor) for role, actor in actors.items() if role != "support"])
    desk.begin(host, refund, 1)
    # Support has no actor: its turn is owed, and nobody is asked.
    assert await asked_by(dispatcher) == []
    # Its actor comes after the turn did.  It is asked that turn, and the return goes to its end,
    # as under a dispatcher that began with every actor: the order in which actors come does not matter.
    dispatcher.assign(refund, "support", actors["support"])
    asks = await asked_by(dispatcher)
    assert sent(asks[0]) == (None, "support", "Approve") and Engine(refund).done(desk.whole(refund, log)["R-1"])
    with pytest.raises(ValueError, match="'support' of protocol 'Refund' has two actors"):
        dispatcher.assign(refund, "support", actors["support"])
    with pytest.raises(ValueError, match="does not take the role 'nobody'"):
        dispatcher.assign(refund, "nobody", actors["support"])

    # The actor is taken away: the next return waits for support.  Taking away what is not there does nothing.
    dispatcher.unassign(refund, "support")
    dispatcher.unassign(refund, "support")
    desk.begin(host, refund, 2)
    assert await asked_by(dispatcher) == [] and len(host.turns(refund.content_hash, "support")) == 1
    # An actor that is given while the dispatcher waits for an entry ends the wait, and is asked.
    waiting = asyncio.create_task(asked_by(dispatcher, 1, idle=None))
    await asyncio.sleep(0.05)
    dispatcher.assign(refund, "support", actors["support"])
    (first,) = await asyncio.wait_for(waiting, 5.0)
    # The desk's support rejects the second return.
    assert sent(first) == (None, "support", "Reject")
    await asked_by(dispatcher)
    assert Engine(refund).done(desk.whole(refund, log)["R-2"])


async def test_disp_25_a_fault_of_a_actor_goes_to_whoever_gave_it_and_the_turn_stays_owed(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = desk_host(log, refund)
    actors = {role: actor for _, role, actor in desk.actors(refund)}
    others = [(refund, role, actor) for role, actor in actors.items() if role != "support"]
    faults: list[Exception] = []

    def broken(turn: Turn) -> Any:
        raise RuntimeError("a fault of the actor")

    dispatcher = Dispatcher(host, log, others, policy=QUICK)
    desk.begin(host, refund, 1)
    dispatcher.assign(refund, "support", broken, fault=faults.append)
    # The policy does not name the error.  It does not come out of ``run``: the actor is withdrawn, and whoever gave it is told.
    (asked,) = await asked_by(dispatcher)
    assert asked["failed"] == {"error": "RuntimeError", "why": "a fault of the actor", "kind": "fault", "retry_after": None} and asked["submitted"] is None
    assert [str(fault) for fault in faults] == ["a fault of the actor"]
    # Nothing is written for the turn and nothing is parked: the turn is owed, and nobody is asked for it.
    assert host.parked() == [] and len(host.turns(refund.content_hash, "support")) == 1
    assert await asked_by(dispatcher) == []
    # An actor that is given again is asked the turn.
    dispatcher.assign(refund, "support", actors["support"])
    asks = await asked_by(dispatcher)
    assert sent(asks[0]) == (None, "support", "Approve") and Engine(refund).done(desk.whole(refund, log)["R-1"])

    # The actors that a dispatcher begins with take a fault by the name of the protocol and the role.
    desk.begin(host, refund, 2)
    second = Dispatcher(host, log, [*others, (refund, "support", broken)], policy=QUICK, faults={("Refund", "support"): faults.append})
    (asked,) = await asked_by(second)
    assert asked["failed"] is not None and asked["failed"]["kind"] == "fault" and len(faults) == 2


# -- lanes: the dispatcher says which turn is due, and whoever drives it asks ------------


async def given_by(dispatcher: Dispatcher, limit: int | None = None, *, idle: float | None = 0.0) -> list[PendingDispatch]:
    """The turns that *dispatcher* gives out: each to the end of the log,
    or the first *limit* of them.  Nobody is asked."""
    found: list[PendingDispatch] = []
    async with aclosing(dispatcher.pending(idle=idle)) as due:
        async for given in due:
            found.append(given)
            if len(found) == limit:
                break
    return found


async def nothing_given(dispatcher: Dispatcher, within: float = 0.2) -> bool:
    """Whether *dispatcher* gives no turn for *within* seconds.  While a
    lane is taken ``due`` does not end, so the wait is cut."""
    try:
        return await asyncio.wait_for(given_by(dispatcher, 1), within) == []
    except TimeoutError:
        return True


def short(due: PendingDispatch) -> tuple[int | None, str, str, int]:
    """A due turn in short: its cause, the role, the return, and which ask of the turn it is."""
    return due["cause"], due["turn"]["role"], due["turn"]["templates"][0]["keys"]["returnId"], due["attempt"]


def opened(host: Host, ping: Protocol) -> None:
    """Begin the one enactment of ``Ping`` that the tests use, for ``a``."""
    opening = host.opening(ping.content_hash, "a")
    assert opening is not None
    host.submit("a", Engine.fill(opening["templates"][0], {"id": "p-1", "hello": "hello"}))


def pinged(host: Host, ping: Protocol, n: int, note: str = "by hand") -> None:
    """Send the next ``Ping`` for ``a`` by another way than the dispatcher: its record changes."""
    (turn,) = host.turns(ping.content_hash, "a")
    template = next(template for template in turn["templates"] if template["message"] == "Ping")
    assert host.submit("a", Engine.fill(template, {"n": n, "note": note}))["outcome"]["outcome"] == "accepted"


async def test_disp_26_due_gives_each_due_turn_once_with_its_cause_and_the_number_of_its_ask(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = desk_host(log, refund)
    actors = {role: actor for _, role, actor in desk.actors(refund)}
    desk.begin(host, refund, 2)
    dispatcher = Dispatcher(host, log, desk.actors(refund), policy=QUICK)
    written = len(entries(log))
    # Two returns were begun.  Support's turn of each is given out, in order, and both are out at the same time.
    first = await given_by(dispatcher, 2)
    assert [short(due) for due in first] == [(None, "support", "R-1", 1), (None, "support", "R-2", 1)]
    # Nobody was asked and nothing was written: the dispatcher makes no task, and it gives a turn out once.
    assert len(entries(log)) == written and await nothing_given(dispatcher)

    # Whoever took a turn says what came of it.  The next turn that is due names the entry that caused it.
    for due in first:
        dispatcher.complete(due, actors["support"](due["turn"]))
    (ship,) = await given_by(dispatcher, 1)
    cause = entries(log)[ship["cause"]]  # type: ignore[index]
    assert short(ship)[1:] == ("customer", "R-1", 1) and (cause["kind"], cause["role"], cause["message"]["message"]) == ("received", "customer", "Approve")

    # A turn that failed is given out again when its time has come, as the second ask of the turn, with the same cause.
    failed = await dispatcher.fail(ship, Down("the customer is out"))
    assert failed["failed"] is not None and failed["failed"]["retry_after"] == 0.01
    (again,) = await given_by(dispatcher, 1)
    assert short(again) == (ship["cause"], "customer", "R-1", 2)
    dispatcher.complete(again, actors["customer"](again["turn"]))
    # From there ``run`` takes the return to its end: it is the same dispatcher.
    await asked_by(dispatcher)
    assert Engine(refund).done(desk.whole(refund, log)["R-1"])


async def test_disp_27_a_lane_is_given_out_once_until_it_is_ended_and_a_record_that_changed_meanwhile_is_given_once_after(log: SqliteLog, ping: Protocol) -> None:
    host = Host(log, [(ping, "a"), (ping, "b")])
    dispatcher = Dispatcher(host, log, [(ping, "a", pinger)], policy=QUICK)
    opened(host, ping)
    (first,) = await given_by(dispatcher, 1)
    assert first["attempt"] == 1 and len(first["turn"]["record"]["cells"]) > 0

    # While the lane is taken, the record of ``a`` changes three times.  Its turn is not given out a second time.
    for n in (1, 2, 3):
        pinged(host, ping, n)
        assert await nothing_given(dispatcher, 0.1)
    last = len(entries(log)) - 1

    # The ask ends.  The turn is given once more, for the record as it is now, whatever the number of entries that changed it.
    dispatcher.complete(first, None)
    (again,) = await given_by(dispatcher, 1)
    assert again["attempt"] == 1 and again["cause"] is not None and again["cause"] <= last
    assert len(again["turn"]["record"]["cells"]) > len(first["turn"]["record"]["cells"])
    dispatcher.complete(again, None)
    assert await given_by(dispatcher) == []

    # The same after an ask that failed: the changed record is a new turn, asked as one that did not fail (DISP-21).
    pinged(host, ping, 4)
    (fourth,) = await given_by(dispatcher, 1)
    pinged(host, ping, 5)
    assert await nothing_given(dispatcher, 0.1)
    await dispatcher.fail(fourth, Down("not reached"))
    (fifth,) = await given_by(dispatcher, 1)
    assert fifth["attempt"] == 1
    dispatcher.complete(fifth, None)
    assert await given_by(dispatcher) == []

    # An ask that ends parked.  In the log the turn is parked after the change that came while the ask was open,
    # so it is parked for that record too, and is not given.  A change that comes after it is a new turn (DISP-22).
    pinged(host, ping, 6)
    (sixth,) = await given_by(dispatcher, 1)
    pinged(host, ping, 7)
    assert await nothing_given(dispatcher, 0.1)
    await dispatcher.fail(sixth, Refused("not this one"))
    assert await given_by(dispatcher) == [] and len(host.parked()) == 1
    pinged(host, ping, 8)
    (eighth,) = await given_by(dispatcher, 1)
    assert eighth["attempt"] == 1 and host.parked() == []


async def test_disp_28_ended_and_failed_do_what_an_ask_did(tmp_path: Path, ping: Protocol) -> None:
    log = SqliteLog.create(tmp_path / "lanes.sqlite")
    host = Host(log, [(ping, "a"), (ping, "b")])
    told: list[Parked] = []
    faults: list[Exception] = []
    dispatcher = Dispatcher(host, log, [(ping, "a", pinger)], policy=RetryPolicy(transient=(Down,), permanent=(Refused,), attempts=2, delay=0.01), escalate=told.append)
    opened(host, ping)

    def ping_of(due: PendingDispatch, n: int) -> Any:
        template = next(template for template in due["turn"]["templates"] if template["message"] == "Ping")
        return Engine.fill(template, {"n": n, "note": "again"})

    # ``fail``, by the policy: the turn waits and is given again.  ``complete`` submits with the cause and the number of the ask.
    (first,) = await given_by(dispatcher, 1)
    assert (await dispatcher.fail(first, Down("1")))["failed"] == {"error": "Down", "why": "1", "kind": "transient", "retry_after": 0.01}
    (second,) = await given_by(dispatcher, 1)
    asked = dispatcher.complete(second, ping_of(second, 1))
    assert asked["attempt"] == 2 and asked["submitted"] is not None and asked["submitted"]["offset"] is not None
    assert entries(log)[asked["submitted"]["offset"]]["envelope"] == {"cause": second["cause"], "attempt": 2}

    # An ask that gives nothing writes nothing, and its lane is free: the next change of the record is given out.
    (third,) = await given_by(dispatcher, 1)
    written = len(entries(log))
    assert dispatcher.complete(third, None)["submitted"] is None and len(entries(log)) == written

    # ``fail`` at the last ask of the policy, or with an error that it names as permanent: parked, and the operator is told.
    pinged(host, ping, 2)
    (fourth,) = await given_by(dispatcher, 1)
    parked = await dispatcher.fail(fourth, Refused("not this one"))
    assert parked["failed"] is not None and (parked["failed"]["kind"], parked["failed"]["retry_after"]) == ("permanent", None)
    assert len(told) == 1 and [turn["role"] for turn in host.parked()] == ["a"]

    # ``fail`` with an error that the policy does not name: whoever gave the actor with a fault is told, and the actor is withdrawn.
    assert dispatcher.release(ping.content_hash, "a", {"id": "p-1"})
    (fifth,) = await given_by(dispatcher, 1)
    dispatcher.unassign(ping, "a")
    dispatcher.assign(ping, "a", pinger, fault=faults.append)
    fault = await dispatcher.fail(fifth, RuntimeError("a fault"))
    assert fault["failed"] == {"error": "RuntimeError", "why": "a fault", "kind": "fault", "retry_after": None} and [str(error) for error in faults] == ["a fault"]
    # With nobody to take it, the error is raised again, and the lane is free all the same.
    dispatcher.assign(ping, "a", pinger)
    (sixth,) = await given_by(dispatcher, 1)
    with pytest.raises(RuntimeError, match="nobody takes this"):
        await dispatcher.fail(sixth, RuntimeError("nobody takes this"))
    pinged(host, ping, 3)
    assert len(await given_by(dispatcher, 1)) == 1


async def test_disp_29_run_asks_one_turn_at_a_time(log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    host = desk_host(log, refund)
    actors = {role: actor for _, role, actor in desk.actors(refund)}
    open_now: list[str] = []
    most = 0

    def slowly(role: str) -> Any:
        async def actor(turn: Turn) -> Any:
            nonlocal most
            open_now.append(role)
            most = max(most, len(open_now))
            await asyncio.sleep(0.005)
            open_now.remove(role)
            return actors[role](turn)

        return actor

    desk.begin(host, refund, 3)
    dispatcher = Dispatcher(host, log, [(refund, role, slowly(role)) for role in actors])
    asks = await asked_by(dispatcher)
    # Three returns side by side, and no two asks at the same time: each ask ended before the next turn was taken.
    assert most == 1 and len(asks) >= 9
    assert [sent(asked) for asked in asks[:3]] == [(None, "support", "Approve"), (None, "support", "Reject"), (None, "support", "Approve")]
    assert sorted(name for name, record in desk.whole(refund, log).items() if Engine(refund).done(record)) == ["R-1", "R-2", "R-3"]


async def test_disp_30_an_ask_that_is_cut_is_dropped_and_its_turn_is_given_out_again_with_the_same_number(log: SqliteLog, ping: Protocol) -> None:
    host = Host(log, [(ping, "a"), (ping, "b")])
    entered = asyncio.Event()
    calls = 0

    async def stuck(turn: Turn) -> Any:
        nonlocal calls
        calls += 1
        entered.set()
        await asyncio.Event().wait()

    dispatcher = Dispatcher(host, log, [(ping, "a", stuck)], policy=QUICK)
    opened(host, ping)
    (first,) = await given_by(dispatcher, 1)
    written = len(entries(log))

    # ``execute`` is cancelled while the actor works.  Nothing is written, and the turn is given out again as it was.
    task = asyncio.create_task(dispatcher.execute(first))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(entries(log)) == written
    (again,) = await given_by(dispatcher, 1)
    assert (again["cause"], again["attempt"]) == (first["cause"], 1) and calls == 1

    # The second ask of a turn that is cut is its second ask when it is given again.
    await dispatcher.fail(again, Down("1"))
    (second,) = await given_by(dispatcher, 1)
    assert second["attempt"] == 2
    dispatcher.abort(second)
    (third,) = await given_by(dispatcher, 1)
    assert (third["cause"], third["attempt"]) == (first["cause"], 2)

    # A turn whose role has lost its actor is not asked: ``execute`` gives nothing, and the turn is owed until an actor comes.
    dispatcher.unassign(ping, "a")
    assert await dispatcher.execute(third) is None and await given_by(dispatcher) == []
    dispatcher.assign(ping, "a", lambda turn: None)
    assert len(await given_by(dispatcher, 1)) == 1


def test_transient_and_permanent_base_classes_classify_under_default_policy() -> None:
    from tinderbox.host import PermanentError, TransientError

    class TempUnavailable(TransientError):
        pass

    class BadInput(PermanentError):
        pass

    class PermanentOverTransient(PermanentError, TransientError):
        pass

    policy = RetryPolicy()
    assert isinstance(TempUnavailable("x"), policy.failures)
    assert policy.kind(TempUnavailable("x")) == "transient"
    assert isinstance(BadInput("x"), policy.failures)
    assert policy.kind(BadInput("x")) == "permanent"
    assert policy.kind(PermanentOverTransient("x")) == "permanent"
    assert not isinstance(RuntimeError("bug"), policy.failures)
