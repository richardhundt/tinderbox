"""End-to-end protocol migration tests across Runtime, RoleActor, Bridge, and REST."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from charter.engine import Engine
from charter.model.protocol import Protocol
from firebox import Entry, Kernel, plugins

from tinderbox.bridge import Bridge
from tinderbox.host import SqliteState, Turn
from tinderbox.identity import ALL_ROLES
from tinderbox.knowledge import Ontology
from tinderbox.log import Log, SqliteLog
from tinderbox.rest import RestApp
from tinderbox.rest.events import event_filter
from tinderbox.runtime import Feed, Runtime, compile_protocol, load_protocol
from tinderbox.service import KnowledgeService

TICKET_V1_CHARTER = """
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

TICKET_V2_CHARTER = """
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

ONTOLOGY: dict[str, Any] = {
    "entity_types": [
        {
            "label": "Ticket",
            "properties": [
                {"name": "ticket_id", "identity": True},
                {"name": "summary"},
                {"name": "resolution"},
            ],
        }
    ],
    "relationships": [],
}

FACTS = {
    "Ticket": {
        "OpenTicket": [{"entity": "Ticket", "id": "ticketId", "set": {"summary": "summary"}}],
        "Resolve": [{"entity": "Ticket", "id": "ticketId", "set": {"resolution": "resolution"}}],
    }
}

WORKED: list[tuple[str, str, str]] = []


def resolve_all(turn: Turn) -> Any:
    tid = turn["record"]["entry"]["ticketId"]
    WORKED.append(("all", turn["protocol"], tid))
    return Engine.fill(turn["templates"][0], {"resolution": f"fixed-{tid}"})


def resolve_v1_only(turn: Turn) -> Any:
    tid = turn["record"]["entry"]["ticketId"]
    WORKED.append(("v1", turn["protocol"], tid))
    return Engine.fill(turn["templates"][0], {"resolution": f"legacy-{tid}"})


def resolve_v2_only(turn: Turn) -> Any:
    tid = turn["record"]["entry"]["ticketId"]
    WORKED.append(("v2", turn["protocol"], tid))
    return Engine.fill(turn["templates"][0], {"resolution": f"modern-{tid}"})


async def _until(condition: Callable[[], bool], within: float = 5.0) -> None:
    async with asyncio.timeout(within):
        while not condition():
            await asyncio.sleep(0.01)


def _write_protocol(path: Path, charter_text: str) -> Protocol:
    document = compile_protocol(charter_text)
    path.write_text(json.dumps(document), encoding="utf-8")
    return load_protocol(path)


async def test_runtime_and_role_actor_drain_v1_while_opening_v2(tmp_path: Path) -> None:
    """RoleActor defaults to versions='all' (draining v1 + serving v2) and supports versions='active' and protocol_hash pinning."""
    v1 = _write_protocol(tmp_path / "ticket-v1.protocol.json", TICKET_V1_CHARTER)
    v2 = _write_protocol(tmp_path / "ticket-v2.protocol.json", TICKET_V2_CHARTER)
    log_path = tmp_path / "work.sqlite"
    state_path = tmp_path / "work.state"

    # 1. Open T-1 under v1.
    with SqliteLog.create(log_path) as log, SqliteState.create(state_path) as state:
        rt1 = Runtime(log, [v1], state=state)
        opening = rt1.acting("Ticket/requester").opening()
        assert opening is not None
        rt1.acting("Ticket/requester").submit(
            Engine.fill(opening["templates"][0], {"ticketId": "T-1", "summary": "v1 ticket"}),
            by="alice",
        )

    # 2. Restart with ONLY v2 configured; mount FunctionRole with versions='active' first.
    WORKED.clear()
    base_entries = [
        Entry(id="log", name="sqlite-log", config={"file": "work.sqlite"}),
        Entry(id="state", name="sqlite-state", config={"file": "work.state"}),
        Entry(id="runtime", name="runtime", config={"protocols": ["ticket-v2.protocol.json"]}),
    ]
    active_only = [
        *base_entries,
        Entry(
            id="worker",
            name="function",
            config={"role": "Ticket/worker", "function": f"{__name__}:resolve_v2_only", "versions": "active"},
        ),
    ]
    async with Kernel(plugins(active_only), root=tmp_path) as kernel:
        runtime = kernel.get(Runtime)
        assert set(runtime.draining()) == {v1.content_hash}
        assert [p.content_hash for p in runtime.versions("Ticket")] == [v2.content_hash, v1.content_hash]

        # Opening always targets v2; worker.turns() spans both v2 and draining v1.
        opening_v2 = runtime.acting("Ticket/requester").opening()
        assert opening_v2 is not None and opening_v2["protocol"] == v2.content_hash
        runtime.acting("Ticket/requester").submit(
            Engine.fill(opening_v2["templates"][0], {"ticketId": "T-2", "summary": "v2 ticket", "priority": "high"}),
            by="alice",
        )
        await _until(lambda: any(tid == "T-2" for _, _, tid in WORKED))
        await asyncio.sleep(0.05)
        # Active-only actor resolved T-2 (v2) and intentionally did NOT touch T-1 (v1).
        assert WORKED == [("v2", v2.content_hash, "T-2")]
        assert [t["record"]["entry"]["ticketId"] for t in runtime.acting("Ticket/worker").turns()] == ["T-1"]

    # 3. Restart with default versions='all': T-1 (v1) drains automatically alongside new T-3 (v2).
    WORKED.clear()
    all_versions = [
        *base_entries,
        Entry(
            id="worker",
            name="function",
            config={"role": "Ticket/worker", "function": f"{__name__}:resolve_all"},
        ),
    ]
    async with Kernel(plugins(all_versions), root=tmp_path) as kernel:
        runtime = kernel.get(Runtime)
        opening_v2 = runtime.acting("Ticket/requester").opening()
        assert opening_v2 is not None
        runtime.acting("Ticket/requester").submit(
            Engine.fill(opening_v2["templates"][0], {"ticketId": "T-3", "summary": "v2 third", "priority": "normal"}),
            by="alice",
        )
        await _until(lambda: {tid for _, _, tid in WORKED} == {"T-1", "T-3"})
        assert sorted(WORKED) == sorted([("all", v1.content_hash, "T-1"), ("all", v2.content_hash, "T-3")])
        assert runtime.acting("Ticket/worker").turns() == []

    # 4. Two separate actors pinned by protocol_hash (v1) vs versions='active' (v2) coexist cleanly.
    with SqliteLog.open(log_path) as log, SqliteState.open(state_path) as state:
        rt_seed = Runtime(log, [v2], state=state)
        op_v1 = rt_seed.host.opening(v1.content_hash, "requester")
        op_v2 = rt_seed.host.opening(v2.content_hash, "requester")
        assert op_v1 is not None and op_v2 is not None
        rt_seed.host.submit("requester", Engine.fill(op_v1["templates"][0], {"ticketId": "T-4", "summary": "v1 pinned"}))
        rt_seed.host.submit("requester", Engine.fill(op_v2["templates"][0], {"ticketId": "T-5", "summary": "v2 active", "priority": "low"}))

    WORKED.clear()
    split_actors = [
        *base_entries,
        Entry(
            id="worker_v1",
            name="function",
            config={"role": "Ticket/worker", "function": f"{__name__}:resolve_v1_only", "protocol_hash": v1.content_hash},
        ),
        Entry(
            id="worker_v2",
            name="function",
            config={"role": "Ticket/worker", "function": f"{__name__}:resolve_v2_only", "versions": "active"},
        ),
    ]
    async with Kernel(plugins(split_actors), root=tmp_path) as kernel:
        await _until(lambda: {tid for _, _, tid in WORKED} == {"T-4", "T-5"})
        assert sorted(WORKED) == sorted([("v1", v1.content_hash, "T-4"), ("v2", v2.content_hash, "T-5")])


async def test_bridge_and_rest_work_across_active_and_draining_versions(tmp_path: Path) -> None:
    """Bridge projects facts from both v1 and v2; REST turns, wildcard POST /messages, and SSE ?protocol= span both versions."""
    v1 = _write_protocol(tmp_path / "ticket-v1.protocol.json", TICKET_V1_CHARTER)
    v2 = _write_protocol(tmp_path / "ticket-v2.protocol.json", TICKET_V2_CHARTER)

    with KnowledgeService.create(tmp_path / "kb", Ontology.model_validate(ONTOLOGY)) as service:
        await service.administration.load(json.loads((tmp_path / "ticket-v2.protocol.json").read_text(encoding="utf-8")))
        alice_key = await service.administration.add("alice")
        await service.administration.bind("alice", "Ticket/requester")
        await service.administration.bind("alice", "Ticket/worker")
        await service.administration.bind("alice", "operator")
        for scope in ("runtime.log:read", "runtime.parked:read", "runtime.parked:write", "runtime.consumers:read", "runtime.consumers:write"):
            await service.administration.grant("operator", scope)
        for scope in ("Ticket:write", "knowledge.marks:read", "knowledge.marks:write"):
            await service.administration.grant("bridge", scope)

    # Create T-1 under v1 before upgrading to v2.
    with SqliteLog.create(tmp_path / "work.sqlite") as log, SqliteState.create(tmp_path / "work.state") as state:
        rt1 = Runtime(log, [v1], state=state)
        op1 = rt1.acting("Ticket/requester").opening()
        assert op1 is not None
        rt1.acting("Ticket/requester").submit(
            Engine.fill(op1["templates"][0], {"ticketId": "T-1", "summary": "legacy issue"}),
            by="alice",
        )

    # Start full deployment with ONLY v2 configured (including BridgePlugin, Rest, RuntimeRoutes, EventRoutes).
    entries = [
        Entry(id="log", name="sqlite-log", config={"file": "work.sqlite"}),
        Entry(id="state", name="sqlite-state", config={"file": "work.state"}),
        Entry(id="knowledge", name="knowledge-server", config={"directory": "kb"}),
        Entry(id="runtime", name="runtime", config={"protocols": ["ticket-v2.protocol.json"]}),
        Entry(id="bridge", name="bridge", config={"as": "bridge", "facts": FACTS}),
        Entry(id="rest", name="rest", config={"title": "Tickets"}),
        Entry(id="turns", name="runtime-routes"),
        Entry(id="events", name="event-routes"),
    ]

    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        app = kernel.get(RestApp).build()
        bridge = kernel.get(Bridge)
        kb = kernel.get(KnowledgeService).knowledge
        log = kernel.get(Log)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://tickets") as client:
            # Issue a wildcard (*) token for alice so POST /messages uses _sender_role_of across versions.
            token_resp = await client.post("/token", data={"username": "alice", "password": alice_key, "scope": ALL_ROLES})
            assert token_resp.status_code == 200, token_resp.text
            headers = {"Authorization": f"Bearer {token_resp.json()['access_token']}"}

            # GET /opening returns v2.
            opening = await client.get("/opening", params={"role": "Ticket/requester"}, headers=headers)
            assert opening.status_code == 200 and opening.json()["protocol"] == v2.content_hash

            # POST /messages opens T-2 on v2 via wildcard token.
            open_tx = Engine.fill(opening.json()["templates"][0], {"ticketId": "T-2", "summary": "modern issue", "priority": "high"})
            sent_v2 = await client.post("/messages", json={"transaction": open_tx}, headers=headers)
            assert sent_v2.status_code == 201

            # GET /turns?role=Ticket/worker returns BOTH T-2 (v2) and T-1 (draining v1).
            worker_turns = (await client.get("/turns", params={"role": "Ticket/worker"}, headers=headers)).json()
            assert {(t["protocol"], t["keys"]["ticketId"]) for t in worker_turns} == {
                (v1.content_hash, "T-1"),
                (v2.content_hash, "T-2"),
            }

            # Resolve BOTH T-1 (draining v1) and T-2 (active v2) via wildcard POST /messages.
            for turn in worker_turns:
                tid = turn["keys"]["ticketId"]
                resolve_tx = Engine.fill(turn["templates"][0], {"resolution": f"resolved-{tid}"})
                sent = await client.post("/messages", json={"transaction": resolve_tx}, headers=headers)
                assert sent.status_code == 201, sent.text

            # Bridge projects both v1 (T-1) and v2 (T-2) into the knowledge base.
            await _until(lambda: bridge.offset == log.end())
            t1 = await kb.get("Ticket", "T-1")
            t2 = await kb.get("Ticket", "T-2")
            assert t1.properties == {"ticket_id": "T-1", "summary": "legacy issue", "resolution": "resolved-T-1"}
            assert t2.properties == {"ticket_id": "T-2", "summary": "modern issue", "resolution": "resolved-T-2"}

            # Verify event_filter matches both versions for ?protocol=Ticket and one version for ?protocol=<hash>.
            feed = Feed(kernel.get(Runtime))
            by_name = event_filter(feed, protocol="Ticket", keys=None)
            by_v1 = event_filter(feed, protocol=v1.content_hash, keys=None)
            all_entries = [kept.value for kept in log.read(0, 100)]
            assert {e.get("protocol") or e.get("message", {}).get("protocol") for e in all_entries if by_name(e)} == {
                v1.content_hash,
                v2.content_hash,
            }
            assert {e.get("protocol") or e.get("message", {}).get("protocol") for e in all_entries if by_v1(e)} == {
                v1.content_hash,
            }
