"""Tests for content-addressed protocol versioning and zero-downtime draining in ``Host``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from charter.ail import Charters
from charter.engine import Engine
from charter.model.protocol import Protocol
from charter.protocol import ProtocolDocument

from tinderbox.host import (
    DEFINED,
    FORM,
    PROTOCOL_FORM,
    Host,
    InvalidLogEntryError,
    SqliteState,
    StateMismatchError,
)
from tinderbox.log import SqliteLog

TICKET_V1 = """
protocol Ticket {
  roles { requester: Agent; worker: Agent; }
  bindings {
    ticketId: String @key;
    summary: String;
    resolution: String;
  }
  messages {
    requester -> worker.OpenTicket { out ticketId; out summary; }
    worker -> requester.Resolve { in ticketId; in summary; out resolution; }
  }
}
"""

TICKET_V2 = """
protocol Ticket {
  roles { requester: Agent; worker: Agent; }
  bindings {
    ticketId: String @key;
    summary: String;
    priority: String;
    resolution: String;
  }
  messages {
    requester -> worker.OpenTicket { out ticketId; out summary; out priority; }
    worker -> requester.Resolve { in ticketId; in summary; in priority; out resolution; }
  }
}
"""


def _compile(source: str, name: str = "Ticket") -> Protocol:
    return ProtocolDocument.from_json(Charters().documents(source)[name]).protocol


def _roles(protocol: Protocol) -> list[tuple[Protocol, str]]:
    return [(protocol, role.name) for role in protocol.roles]


def _open_ticket(host: Host, protocol: Protocol, values: dict[str, Any]) -> Any:
    opening = host.opening(protocol.content_hash, "requester")
    assert opening is not None
    return host.submit("requester", Engine.fill(opening["templates"][0], values))


def test_empty_log_protocol_upgrade_preserves_state(tmp_path: Path) -> None:
    """Recompiling a protocol on an empty log updates Mark.roles without StateMismatchError."""
    v1, v2 = _compile(TICKET_V1), _compile(TICKET_V2)
    assert v1.content_hash != v2.content_hash

    with SqliteLog.create(tmp_path / "log.sqlite") as log, SqliteState.create(tmp_path / "host.state") as state:
        Host(log, _roles(v1), state)
        mark = state.mark()
        assert mark is not None and mark.offset == 0

    with SqliteLog.open(tmp_path / "log.sqlite") as log, SqliteState.open(tmp_path / "host.state") as state:
        upgraded = Host(log, _roles(v2), state)
        assert upgraded.draining_protocols == frozenset()
        assert set(upgraded.protocols) == {v2.content_hash}
        result = _open_ticket(upgraded, v2, {"ticketId": "T-1", "summary": "printer", "priority": "high"})
        assert result["outcome"]["outcome"] == "accepted"


def test_unused_protocol_swap_on_non_empty_log_preserves_state(tmp_path: Path, order: Protocol) -> None:
    """Swapping a protocol that has zero enactments on a non-empty log succeeds without StateMismatchError."""
    v1, v2 = _compile(TICKET_V1), _compile(TICKET_V2)
    order_roles = _roles(order)
    seed = {"orderId": "O-1", "budget": "50.00"}

    with SqliteLog.create(tmp_path / "log.sqlite") as log, SqliteState.create(tmp_path / "host.state") as state:
        host = Host(log, order_roles + _roles(v1), state)
        opening = host.opening(order.content_hash, "buyer", seed=seed)
        assert opening is not None
        assert host.submit("buyer", Engine.fill(opening["templates"][0], {"item": "lamp"}), seed=seed)["outcome"]["outcome"] == "accepted"
        assert log.end() > 0 and state.has_rows(order.content_hash) and not state.has_rows(v1.content_hash)

    with SqliteLog.open(tmp_path / "log.sqlite") as log, SqliteState.open(tmp_path / "host.state") as state:
        upgraded = Host(log, order_roles + _roles(v2), state)
        assert upgraded.draining_protocols == frozenset()
        assert len(upgraded.records(order.content_hash, "seller")) == 1
        assert _open_ticket(upgraded, v2, {"ticketId": "T-1", "summary": "desk", "priority": "low"})["outcome"]["outcome"] == "accepted"


def test_draining_v1_alongside_active_v2_from_state_and_full_replay(tmp_path: Path) -> None:
    """An active v1 enactment drains cleanly under a v2-only host, both via SqliteState and via full log replay."""
    v1, v2 = _compile(TICKET_V1), _compile(TICKET_V2)
    log_path, state_path = tmp_path / "log.sqlite", tmp_path / "host.state"

    # 1. Start on v1 and leave T-1 in flight (waiting for worker to Resolve).
    with SqliteLog.create(log_path) as log, SqliteState.create(state_path) as state:
        host1 = Host(log, _roles(v1), state)
        opened = _open_ticket(host1, v1, {"ticketId": "T-1", "summary": "broken hinge"})
        assert opened["outcome"]["outcome"] == "accepted" and opened["offset"] == 1
        first_entry = log.read(0, 1)[0].value
        assert first_entry["form"] == PROTOCOL_FORM and first_entry["kind"] == DEFINED and first_entry["protocol"] == v1.content_hash
        assert v1.content_hash in state.protocols()

    # 2. Restart with ONLY v2 configured on the existing SqliteState.
    with SqliteLog.open(log_path) as log, SqliteState.open(state_path) as state:
        host2 = Host(log, _roles(v2), state)
        assert host2.draining_protocols == frozenset({v1.content_hash})
        assert set(host2.protocols) == {v1.content_hash, v2.content_hash}

        # Open T-2 under v2 concurrently while T-1 is still pending under v1.
        opened_v2 = _open_ticket(host2, v2, {"ticketId": "T-2", "summary": "flickering light", "priority": "urgent"})
        assert opened_v2["outcome"]["outcome"] == "accepted"

        # Worker completes T-1 (v1) AND T-2 (v2).
        [turn_v1] = host2.turns(v1.content_hash, "worker")
        [turn_v2] = host2.turns(v2.content_hash, "worker")
        assert turn_v1["record"]["entry"] == {"ticketId": "T-1"}
        assert turn_v2["record"]["entry"] == {"ticketId": "T-2"}

        res_v1 = host2.submit("worker", Engine.fill(turn_v1["templates"][0], {"resolution": "replaced hinge"}))
        res_v2 = host2.submit("worker", Engine.fill(turn_v2["templates"][0], {"resolution": "swapped ballast"}))
        assert res_v1["outcome"]["outcome"] == "accepted" and res_v2["outcome"]["outcome"] == "accepted"
        assert host2.turns(v1.content_hash, "worker") == [] and host2.turns(v2.content_hash, "worker") == []
        v1_records = {role: host2.records(v1.content_hash, role) for role in ("requester", "worker")}
        v2_records = {role: host2.records(v2.content_hash, role) for role in ("requester", "worker")}
        assert Engine(v1).done(v1_records["requester"][0]) and Engine(v2).done(v2_records["requester"][0])

    # 3. Delete SqliteState completely and rebuild solely from the log with ONLY v2 configured.
    state_path.unlink()
    with SqliteLog.open(log_path) as log, SqliteState.create(state_path) as fresh_state:
        rebuilt = Host(log, _roles(v2), fresh_state)
        assert rebuilt.draining_protocols == frozenset({v1.content_hash})
        assert {role: rebuilt.records(v1.content_hash, role) for role in ("requester", "worker")} == v1_records
        assert {role: rebuilt.records(v2.content_hash, role) for role in ("requester", "worker")} == v2_records
        assert set(fresh_state.protocols()) == {v1.content_hash, v2.content_hash}


def test_unrelated_protocol_and_tampered_protocol_entry_are_refused(tmp_path: Path, order: Protocol) -> None:
    """HOST-13 still refuses an unrelated protocol log, tampered protocol hashes, and shrinking roles of an in-use protocol."""
    v1, v2 = _compile(TICKET_V1), _compile(TICKET_V2)

    with SqliteLog.create(tmp_path / "ticket.sqlite") as log, SqliteState.create(tmp_path / "ticket.state") as state:
        host = Host(log, _roles(v1), state)
        _open_ticket(host, v1, {"ticketId": "T-1", "summary": "issue"})

        # Unrelated protocol (`Order`) refuses `Ticket`'s log on fresh replay AND on existing state.
        with pytest.raises(InvalidLogEntryError, match="offset 0 is of the protocol sha256:.*which this host was not given"):
            Host(log, _roles(order))
        with pytest.raises(StateMismatchError, match="takes other roles"):
            Host(log, _roles(order), state)

        # Removing a role from an in-use protocol still raises StateMismatchError.
        with pytest.raises(StateMismatchError, match="takes other roles"):
            Host(log, [(v1, "requester")], state)

        # Tampered host.protocol/1 entry (mismatched content hash) is rejected loudly.
        with SqliteLog.create(tmp_path / "tampered.sqlite") as tampered:
            tampered.append({"form": PROTOCOL_FORM, "kind": DEFINED, "protocol": "sha256:" + "0" * 64, "body": v1.to_body()})
            with pytest.raises(InvalidLogEntryError, match="does not match body hash"):
                Host(tampered, _roles(v2))

        # Verify v1 entries still work cleanly on host.
        assert len(host.records(v1.content_hash, "worker")) == 1
        assert any(kept.value["form"] == FORM for kept in log.read(0, 10))
