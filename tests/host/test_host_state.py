"""A host on a state store (``docs/host.md``, HOST-20 to HOST-24, and
DISP-23): what it reads when it starts, what a host that was killed at any
point comes back to, and which state it refuses."""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from charter.engine import Engine
from charter.model.protocol import Protocol

import tinderbox.host.host as host_module
from tinderbox.host import Dispatcher, Host, Mark, MemoryState, Row, SqliteState, StateMismatchError, StateStore, record_values, template_values, turn_values
from tinderbox.log import Entry, SqliteLog

ROLES = ("customer", "support", "carrier", "payments", "finance")


def roles(refund: Protocol, names: Sequence[str] = ROLES) -> list[tuple[Protocol, str]]:
    return [(refund, name) for name in names]


async def to_the_end(host: Host, log: SqliteLog | From | _DyingLog, refund: Protocol, desk: ModuleType) -> None:
    """Ask the actors of the returns desk until nobody has anything to send."""
    async for _ in Dispatcher(host, log, desk.actors(refund)).run():
        pass


def whole(state: StateStore, refund: Protocol) -> dict[str, Any]:
    """Every row of a state, as text that two states are compared by."""
    found: dict[str, Any] = {}
    for role in ROLES:
        for row in state.rows(refund.content_hash, role):
            found[f"{role} {row.enactment.decode()}"] = json.dumps([row.record, row.open, row.parked], sort_keys=True)
    return found


class Killed(Exception):
    """The process died here."""


class Dying:
    """A log and a state of a process that dies: at an append, or at a
    write of the state.  Once it has died, neither takes anything.  With
    *dies* false the one call fails and the process lives: the log refused
    an append, say."""

    def __init__(self, log: SqliteLog, state: StateStore, *, appends: int | None = None, writes: int | None = None, dies: bool = True) -> None:
        self._log, self._state = log, state
        self.appends, self.writes, self.dies, self.dead = appends, writes, dies, False
        self.log, self.state = _DyingLog(self), _DyingState(self, state)


class _DyingLog:
    def __init__(self, of: Dying) -> None:
        self._of = of

    def append(self, value: Any) -> int:
        of = self._of
        if of.dead or of.appends == 0:
            of.dead, of.appends = of.dies, None
            raise Killed("before an append")
        if of.appends is not None:
            of.appends -= 1
        return of._log.append(value)  # pyright: ignore[reportPrivateUsage]

    def read(self, start: int, limit: int) -> list[Entry]:
        return self._of._log.read(start, limit)  # pyright: ignore[reportPrivateUsage]

    def end(self) -> int:
        return self._of._log.end()  # pyright: ignore[reportPrivateUsage]

    def wait(self, offset: int, timeout: float) -> bool:
        return self._of._log.wait(offset, timeout)  # pyright: ignore[reportPrivateUsage]


class Passing:
    """A state that hands each call on to another."""

    def __init__(self, state: StateStore) -> None:
        self._state = state

    def before(self, call: str) -> None:
        """What a subclass does before each call."""

    def mark(self) -> Mark | None:
        self.before("mark")
        return self._state.mark()

    def get(self, protocol: str, role: str, enactment: bytes) -> Row | None:
        self.before("get")
        return self._state.get(protocol, role, enactment)

    def rows(self, protocol: str, role: str) -> list[Row]:
        self.before("rows")
        return self._state.rows(protocol, role)

    def open_rows(self, protocol: str, role: str) -> list[Row]:
        self.before("open_rows")
        return self._state.open_rows(protocol, role)

    def parked(self) -> list[Row]:
        self.before("parked")
        return self._state.parked()

    def protocols(self) -> dict[str, dict[str, Any]]:
        self.before("protocols")
        return self._state.protocols()

    def has_rows(self, protocol: str) -> bool:
        self.before("has_rows")
        return self._state.has_rows(protocol)

    def write(self, rows: Sequence[Row], mark: Mark, protocols: Sequence[tuple[str, Mapping[str, Any]]] = ()) -> None:
        self.before("write")
        self._state.write(rows, mark, protocols)

    def close(self) -> None:
        self._state.close()


class _DyingState(Passing):
    def __init__(self, of: Dying, state: StateStore) -> None:
        super().__init__(state)
        self._of = of

    def before(self, call: str) -> None:
        of = self._of
        if call != "write":
            return
        if of.dead or of.writes == 0:
            of.dead = True
            raise Killed("before a write of the state")
        if of.writes is not None:
            of.writes -= 1


class Counting(Passing):
    """A state that counts its calls."""

    def __init__(self, state: StateStore) -> None:
        super().__init__(state)
        self.calls: dict[str, int] = dict.fromkeys(("get", "rows", "open_rows", "parked", "protocols", "has_rows", "write", "mark"), 0)

    def before(self, call: str) -> None:
        self.calls[call] += 1


class From:
    """A log that is not read below an offset."""

    def __init__(self, log: SqliteLog, least: int) -> None:
        self._log, self.least = log, least
        self.read_from: list[int] = []

    def read(self, start: int, limit: int) -> list[Entry]:
        self.read_from.append(start)
        if start < self.least:
            raise AssertionError(f"the log was read from offset {start}, below {self.least}")
        return self._log.read(start, limit)

    def append(self, value: Any) -> int:
        return self._log.append(value)

    def end(self) -> int:
        return self._log.end()

    def wait(self, offset: int, timeout: float) -> bool:
        return self._log.wait(offset, timeout)


async def test_host_20_a_host_on_a_state_reads_its_log_from_where_the_state_is(tmp_path: Path, log: SqliteLog, refund: Protocol, desk: ModuleType) -> None:
    found = refund.content_hash
    with SqliteState.create(tmp_path / "desk.state") as state:
        first = Host(log, roles(refund), state)
        desk.begin(first, refund, 3)
        await to_the_end(first, log, refund, desk)
        end = log.end()
        # The state is as of the end of the log, with a digest of the entry before, and nothing is owed.
        at = state.mark()
        assert at is not None and (at.offset, at.delivered) == (end, end) and at.digest is not None
        before, records = whole(state, refund), {role: first.records(found, role) for role in ROLES}

    # A host that starts on that state reads one entry, the one before the mark, and nothing below it.
    with SqliteState.open(tmp_path / "desk.state") as state:
        counted, watched = Counting(state), From(log, end - 1)
        again = Host(watched, roles(refund), counted)
        assert watched.read_from == [end - 1, end] and counted.calls["rows"] == 0 and counted.calls["write"] == 0
        # It has the records that the first had, and it wrote nothing.
        assert {role: again.records(found, role) for role in ROLES} == records and log.end() == end and whole(state, refund) == before
        # And it goes on: a new return, to its end.
        watched.least = 0
        desk.begin(again, refund, 4)
        await to_the_end(again, log, refund, desk)
        assert len(again.records(found, "customer")) == 4 and all(Engine(refund).done(record) for record in desk.whole(refund, log).values())

    # A state that is behind its log is caught up from the log: here, a copy that was taken at the third return.
    shutil.copy(tmp_path / "desk.state", tmp_path / "now.state")
    with SqliteState.open(tmp_path / "now.state") as now, SqliteState.create(tmp_path / "new.state") as new, SqliteLog.create(tmp_path / "other.sqlite") as other:
        # (the same run on a second log, stopped after three returns, gives a state that is behind the first log by the fourth)
        behind = Host(other, roles(refund), new)
        desk.begin(behind, refund, 3)
        await to_the_end(behind, other, refund, desk)
        assert whole(new, refund) == before
        watched = From(log, end - 1)
        Host(watched, roles(refund), new)
        assert watched.read_from[0] == end - 1 and whole(new, refund) == whole(now, refund)
        # A new state, on a log that has entries: the host reads the log from its start, and has the same rows.
        with SqliteState.create(tmp_path / "fresh.state") as fresh:
            watched = From(log, 0)
            Host(watched, roles(refund), fresh)
            assert watched.read_from[0] == 0 and whole(fresh, refund) == whole(now, refund)
            at = fresh.mark()
            assert at is not None and (at.offset, at.delivered) == (log.end(), log.end())
            # A state that was made from the log is a state of that log: the next start takes it.
            watched = From(log, log.end() - 1)
            Host(watched, roles(refund), fresh)
            assert watched.read_from == [log.end() - 1, log.end()]


async def test_host_21_a_host_that_is_killed_at_any_point_comes_back_to_what_an_unbroken_run_has(
    tmp_path: Path, refund: Protocol, desk: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A small batch, so that a start on a state that is far behind writes it in several steps.
    monkeypatch.setattr(host_module, "BATCH", 3)

    # The unbroken run: two returns to their end.
    with SqliteLog.create(tmp_path / "whole.sqlite") as log, SqliteState.create(tmp_path / "whole.state") as state:
        counted = Counting(state)
        host = Host(log, roles(refund), counted)
        desk.begin(host, refund, 2)
        await to_the_end(host, log, refund, desk)
        expected, appends, sent = whole(state, refund), log.end(), sorted(json.dumps(kept.value["message"], sort_keys=True) for kept in log.read(0, 1000) if kept.value["kind"] == "sent")
        writes = counted.calls["write"]
    # One write of the state for each call that changed something: fewer than there are entries, since a send and its delivery are one call.
    assert appends > 12 and 6 < writes < appends

    async def killed_and_started_again(name: str, *, appends: int | None = None, writes: int | None = None) -> None:
        at = f"append {appends}" if appends is not None else f"write {writes}"
        with SqliteLog.create(tmp_path / f"{name}.sqlite") as log, SqliteState.create(tmp_path / f"{name}.state") as state:
            dying = Dying(log, state, appends=appends, writes=writes)
            with pytest.raises(Killed):
                host = Host(dying.log, roles(refund), dying.state)
                desk.begin(host, refund, 2)
                await to_the_end(host, dying.log, refund, desk)
                raise AssertionError(f"the run ended and was not killed: {at}")
            # A new process, on the log and the state as the dead one left them.
            host = Host(log, roles(refund), state)
            desk.begin(host, refund, 2)
            await to_the_end(host, log, refund, desk)
            assert whole(state, refund) == expected, f"killed at {at}"
            # Each message was sent once, and the state is as of the end of the log.
            assert sorted(json.dumps(kept.value["message"], sort_keys=True) for kept in log.read(0, 1000) if kept.value["kind"] == "sent") == sent, f"killed at {at}"
            mark = state.mark()
            assert mark is not None and (mark.offset, mark.delivered) == (log.end(), log.end())

    # Killed before each append of the run: also between a send and its delivery.
    for number in range(appends):
        await killed_and_started_again(f"append-{number}", appends=number)
    # Killed before each write of the state: the log has the entries of the call, and the state has not.
    for number in range(writes):
        await killed_and_started_again(f"write-{number}", writes=number)

    # Killed while it starts on a state that is far behind: the state is written in steps, and each step can be the last.
    for number in range(4):
        with SqliteLog.open(tmp_path / "whole.sqlite") as log, SqliteState.create(tmp_path / f"start-{number}.state") as state:
            dying = Dying(log, state, writes=number)
            with pytest.raises(Killed):
                Host(dying.log, roles(refund), dying.state)
            at = state.mark()
            assert (at is None) == (number == 0) and (at is None or at.offset == 3 * number)
            Host(log, roles(refund), state)
            assert whole(state, refund) == expected and log.end() == appends


async def test_host_22_a_host_that_dies_between_a_send_and_its_delivery_owes_the_delivery(tmp_path: Path, refund: Protocol, desk: ModuleType) -> None:
    found = refund.content_hash
    with SqliteLog.create(tmp_path / "desk.sqlite") as log, SqliteState.create(tmp_path / "desk.state") as state:
        # The third append of the first call is the delivery of the customer's request to support (offset 0 is
        # the protocol entry, offset 1 is the send). The log refuses delivery and the process lives: the state
        # is written with what the host has, and says what is owed.
        dying = Dying(log, state, appends=2, dies=False)
        host = Host(dying.log, roles(refund), dying.state)
        with pytest.raises(Killed):
            desk.begin(host, refund, 1)
        mark = state.mark()
        assert mark is not None and (mark.offset, mark.delivered) == (2, 1)
        assert [kept.value["kind"] for kept in log.read(0, 10)] == ["defined", "sent"] and state.rows(found, "support") == []
        # The next start offers the send again, and writes the entry of its delivery.
        again = Host(log, roles(refund), state)
        mark = state.mark()
        assert mark is not None and (mark.offset, mark.delivered) == (3, 3)
        assert [(kept.value["kind"], kept.value["envelope"]) for kept in log.read(0, 10) if kept.value["form"] == "host.entry/1"] == [("sent", {"by": "desk.py"}), ("received", {"sent_at": 1})]
        assert len(again.turns(found, "support")) == 1
        # A third start has nothing to offer, and writes nothing.
        Host(log, roles(refund), state)
        assert log.end() == 3


async def test_host_22_what_is_owed_is_kept_while_a_host_catches_its_state_up_in_steps(tmp_path: Path, refund: Protocol, desk: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host_module, "BATCH", 3)
    found = refund.content_hash
    with SqliteLog.create(tmp_path / "desk.sqlite") as log:
        # A host that takes the customer alone sends five requests, and none is delivered: support is not here.
        desk.begin(Host(log, roles(refund, ["customer"])), refund, 5)
        assert [kept.value["kind"] for kept in log.read(0, 10)] == ["defined"] + ["sent"] * 5
        # A host with every role starts on a new state, and is killed when it has written the first step of it.
        with SqliteState.create(tmp_path / "desk.state") as state:
            dying = Dying(log, state, writes=1)
            with pytest.raises(Killed):
                Host(dying.log, roles(refund), dying.state)
            mark = state.mark()
            # The state has three entries, and says that each send from the start on is still owed.
            assert mark is not None and (mark.offset, mark.delivered) == (3, 0) and state.rows(found, "support") == []
            # The next start folds the rest and offers each of the five, not only the ones after its mark.
            host = Host(log, roles(refund), state)
            assert len(host.turns(found, "support")) == 5 and log.end() == 11
            mark = state.mark()
            assert mark is not None and (mark.offset, mark.delivered) == (11, 11)
            # Killed in the middle of the offering: what was offered is not offered again, and the rest is.
        with SqliteState.create(tmp_path / "second.state") as state, SqliteLog.create(tmp_path / "second.sqlite") as second:
            desk.begin(Host(second, roles(refund, ["customer"])), refund, 5)
            dying = Dying(second, state, appends=4)
            with pytest.raises(Killed):
                Host(dying.log, roles(refund), dying.state)
            # Batch 1 covered offset 0 (protocol) plus two sends, writing two deliveries; batch 2 wrote two more before dying on the fifth.
            mark = state.mark()
            assert second.end() == 10 and mark is not None and (mark.offset, mark.delivered) == (8, 3)
            host = Host(second, roles(refund), state)
            assert len(host.turns(found, "support")) == 5 and second.end() == 11
            assert sorted(kept.value["envelope"]["sent_at"] for kept in second.read(6, 10)) == [1, 2, 3, 4, 5]


async def test_host_23_a_state_that_is_not_of_this_log_and_these_roles_is_refused(tmp_path: Path, refund: Protocol, order: Protocol, desk: ModuleType) -> None:
    with SqliteLog.create(tmp_path / "long.sqlite") as long, SqliteState.create(tmp_path / "long.state") as state:
        host = Host(long, roles(refund), state)
        desk.begin(host, refund, 2)
        await to_the_end(host, long, refund, desk)
        rows = whole(state, refund)

        # Other roles: the rows of a host that takes all five are not the rows of one that takes two.
        with pytest.raises(StateMismatchError, match="takes other roles"):
            Host(long, roles(refund, ["customer", "support"]), state)
        with pytest.raises(StateMismatchError, match="takes other roles"):
            Host(long, [(order, "buyer")], state)

        # Ahead of the log: the log ends before the offset that the state is as of.  The log is what is true, so this is said.
        with SqliteLog.create(tmp_path / "short.sqlite") as short:
            for kept in long.read(0, 5):
                short.append(kept.value)
            with pytest.raises(StateMismatchError, match=f"as of offset {long.end()}, and the log ends before that: the log has lost entries"):
                Host(short, roles(refund), state)

        # Of another log that is as long: the entry before the mark is another one.
        with SqliteLog.create(tmp_path / "other.sqlite") as other:
            entries = [kept.value for kept in long.read(0, 1000)]
            for value in entries[:-1]:
                other.append(value)
            other.append({**entries[-1], "envelope": {"another": "log"}})
            with pytest.raises(StateMismatchError, match="of another log: the entry before that offset is not the one"):
                Host(other, roles(refund), state)

        # What was refused changed nothing, and the state still fits its own log.
        assert whole(state, refund) == rows
        Host(long, roles(refund), state)

    # The rows in memory are of one host: a second host on the same object is held to the same rule.
    memory = MemoryState()
    with SqliteLog.create(tmp_path / "memory.sqlite") as log:
        desk.begin(Host(log, roles(refund), memory), refund, 1)
        with pytest.raises(StateMismatchError, match="takes other roles"):
            Host(log, roles(refund, ["customer"]), memory)
        assert len(Host(log, roles(refund), memory).records(refund.content_hash, "support")) == 1


async def test_host_24_a_host_reads_the_rows_that_it_is_asked_about_and_a_row_says_whether_its_role_can_send(
    tmp_path: Path, log: SqliteLog, refund: Protocol, desk: ModuleType
) -> None:
    found, engine = refund.content_hash, Engine(refund)
    state = Counting(MemoryState())
    host = Host(log, roles(refund), state)
    desk.begin(host, refund, 4)
    # Three of the four returns go to their end; the fourth waits for support.
    actors = [(of, role, (lambda turn, inner=actor: None if turn["record"]["entry"]["returnId"] == "R-4" else inner(turn))) for of, role, actor in desk.actors(refund)]
    async for _ in Dispatcher(host, log, actors).run():
        pass
    # ``open`` is what the engine says of the record, for each row.
    for role in ROLES:
        for row in state.rows(found, role):
            assert row.open == (len(engine.enabled(row.record, role)) > 0)
    assert sum(row.open for role in ROLES for row in state.rows(found, role)) == 1

    # ``turns`` reads the rows in which the role can send, and no other; ``turn``, ``record`` and ``opening`` read one row.
    state.calls = dict.fromkeys(state.calls, 0)
    [turn] = host.turns(found, "support")
    assert turn["record"]["entry"] == {"returnId": "R-4"} and host.turns(found, "carrier") == []
    assert (state.calls["open_rows"], state.calls["rows"], state.calls["get"]) == (2, 0, 0)
    assert host.turn(found, "support", {"returnId": "R-4"}) == turn and host.turn(found, "support", {"returnId": "R-1"}) is None
    assert host.record(found, "support", {"returnId": "R-1"}) == host.records(found, "support")[0] and host.record(found, "support", {"returnId": "R-9"}) is None
    assert host.record(found, "support", {}) is None and host.opening(found, "customer") is not None
    assert (state.calls["get"], state.calls["rows"]) == (4, 1)
    with pytest.raises(ValueError, match="does not take the role 'nobody'"):
        host.record(found, "nobody", {})
    with pytest.raises(ValueError, match="does not take the role 'nobody'"):
        host.must_take(found, "nobody")

    # DISP-23: a dispatcher that begins reads the rows in which a role can send, and the parked ones, and no other row.
    state.calls = dict.fromkeys(state.calls, 0)
    Dispatcher(host, log, desk.actors(refund))
    assert state.calls["rows"] == 0 and state.calls["get"] == 0 and state.calls["open_rows"] == len(ROLES) and state.calls["parked"] == 1
    with SqliteLog.create(tmp_path / "empty.sqlite") as empty, pytest.raises(ValueError, match="does not take the role 'support'"):
        Dispatcher(Host(empty, roles(refund, ["customer"])), empty, [(refund, "support", lambda turn: None)])


async def test_host_23_additive_new_protocol_preserves_state_while_existing_protocol_change_is_refused(
    tmp_path: Path, refund: Protocol, order: Protocol, desk: ModuleType
) -> None:
    """Adding strictly new protocols to an existing StateStore succeeds,
    preserves existing rows, and updates Mark.roles atomically. Adding a role
    to an already-stored protocol, removing a protocol, or opening against a
    truncated log still raises StateMismatchError."""
    with SqliteLog.create(tmp_path / "live.sqlite") as log, SqliteState.create(tmp_path / "live.state") as state:
        host1 = Host(log, roles(refund), state)
        desk.begin(host1, refund, 2)
        await to_the_end(host1, log, refund, desk)
        before_rows = whole(state, refund)
        before_offset = log.end()

        # Adding a strictly new protocol (`order`) preserves existing refund rows and updates mark.roles.
        order_roles = [(order, r.name) for r in order.roles]
        host2 = Host(log, roles(refund) + order_roles, state)
        assert whole(state, refund) == before_rows
        mark = state.mark()
        assert mark is not None and mark.offset == before_offset
        assert [order.content_hash, order.roles[0].name] in json.loads(mark.roles)

        # New protocol is immediately usable alongside preserved enactments.
        order_seed = {"orderId": "O-1", "budget": "50.00"}
        opening = host2.opening(order.content_hash, "buyer", seed=order_seed)
        assert opening is not None
        assert len(host2.records(refund.content_hash, "support")) == 2

        # Subsequent restart with the extended role set matches directly.
        host3 = Host(log, roles(refund) + order_roles, state)
        assert whole(state, refund) == before_rows
        assert host3.opening(order.content_hash, "buyer", seed=order_seed) is not None

        # Removing an in-use protocol (`refund`, which has rows) is still refused.
        with pytest.raises(StateMismatchError, match="takes other roles"):
            Host(log, order_roles, state)

        # Removing an unused protocol (`order`, which has 0 rows) succeeds cleanly without losing `refund` rows.
        Host(log, roles(refund), state)
        assert whole(state, refund) == before_rows
        # Re-add `order` for the truncated-log check below.
        Host(log, roles(refund) + order_roles, state)

        # Additive new protocol against a truncated log is still refused without mutating state.
        with SqliteLog.create(tmp_path / "short.sqlite") as short:
            for kept in log.read(0, 2):
                short.append(kept.value)
            with pytest.raises(StateMismatchError, match="log has lost entries"):
                Host(short, roles(refund) + order_roles, state)

    # Adding a role to a protocol that is ALREADY stored must still raise StateMismatchError
    # because historical entries for that protocol may have skipped the added role.
    with SqliteLog.create(tmp_path / "partial.sqlite") as log2, SqliteState.create(tmp_path / "partial.state") as state2:
        host_partial = Host(log2, roles(refund, ["customer"]), state2)
        desk.begin(host_partial, refund, 1)
        with pytest.raises(StateMismatchError, match="takes other roles"):
            Host(log2, roles(refund, ["customer", "support"]), state2)


def test_turn_template_and_record_values_helpers(tmp_path: Path, refund: Protocol, desk: ModuleType) -> None:
    """``template_values``, ``record_values``, and ``turn_values`` expose both
    ``@key`` and non-key ``in`` parameters uniformly."""
    with SqliteLog.create(tmp_path / "helpers.sqlite") as log:
        host = Host(log, roles(refund))
        desk.begin(host, refund, 1)
        [turn] = host.turns(refund.content_hash, "support")
        template = turn["templates"][0]

        # @key (`returnId`) is in template["keys"], not template["in"], yet template_values returns both.
        assert "returnId" not in template["in"]
        tvals = template_values(template)
        assert tvals["returnId"] == "R-1"
        assert "item" in tvals

        rvals = record_values(turn["record"])
        assert rvals["returnId"] == "R-1"
        assert rvals["item"] == tvals["item"]

        all_vals = turn_values(turn)
        assert all_vals["returnId"] == "R-1"
        assert all_vals["item"] == tvals["item"]

        msg_vals = turn_values(turn, template["message"])
        assert msg_vals == tvals

        with pytest.raises(KeyError):
            turn_values(turn, "NoSuchMessage")
