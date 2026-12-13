"""Tests for ``AgentActor`` memory continuity (``goldfish`` | ``enactment`` | ``elephant``),
pluggable compaction, turn-aligned window trimming, and ``RoleCard`` / ``RoleDirectory``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from charter.ail.charters import parse_charter
from charter.ail.compiler import Compiler
from charter.engine import Engine
from charter.model.protocol import Protocol
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import UsageLimits

from tinderbox.actors import (
    AgentActor,
    MemoryStore,
    PeerDirectoryCapability,
    RoleCard,
    RoleDirectory,
    TurnContext,
    expects_reply,
    trim_history_window,
)

CONSULT_CHARTER = """
protocol Consult {
  roles {
    lead: Agent;
    worker: Agent;
    advisor: Agent;
  }
  bindings {
    taskId: String @key;
    projectId: String;
    brief: String;
    question: String @private;
    answer: String @private;
    result: String;
  }
  messages {
    lead -> worker.Assign {
      out taskId;
      out projectId;
      out brief;
    }
    worker -> advisor.Ask {
      in taskId;
      in projectId;
      in brief;
      out question;
      nil result;
    }
    advisor -> worker.Reply {
      in taskId;
      in question;
      out answer;
    }
    worker -> lead.Done {
      in taskId;
      in projectId;
      in brief;
      out result;
      nil question;
    }
    worker -> lead.DoneAfterAsk {
      in taskId;
      in projectId;
      in brief;
      in answer;
      out result;
    }
  }
}
"""


def _consult_protocol() -> Protocol:
    return Compiler().compile(parse_charter(CONSULT_CHARTER), source=CONSULT_CHARTER)["Consult"]


def _start_enactment(
    protocol: Protocol,
    *,
    task_id: str,
    project_id: str = "proj-a",
    brief: str = "Solve task",
) -> tuple[Engine, dict[str, Any]]:
    eng = Engine(protocol)
    recs = {r: eng.initial_record({}) for r in ("lead", "worker", "advisor")}
    tpl = eng.enabled(recs["lead"], "lead")[0]
    tx = Engine.fill(tpl, {"taskId": task_id, "projectId": project_id, "brief": brief})
    out = eng.decide(recs["lead"], tx)
    assert out["outcome"] == "accepted"
    recs["lead"] = eng.apply(recs["lead"], out)
    rout = eng.receive(recs["worker"], eng.sent_message(out))
    assert rout["outcome"] == "accepted"
    recs["worker"] = eng.apply(recs["worker"], rout)
    return eng, recs


def test_expects_reply_and_turn_aligned_trimming() -> None:
    proto = _consult_protocol()
    assert expects_reply(proto, "Consult/worker", "Ask") is True
    assert expects_reply(proto, "Consult/worker", "Done") is False
    assert expects_reply(proto, "Consult/worker", "DoneAfterAsk") is False
    assert expects_reply(proto, "Consult/advisor", "Reply") is False

    # Turn 1 has 4 messages (User -> ToolCall -> ToolReturn -> Text); Turn 2 has 2 messages (User -> Text).
    history: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart(content="turn1")]),
        ModelResponse(parts=[ToolCallPart(tool_name="probe", args={}, tool_call_id="c1")]),
        ModelRequest(parts=[ToolReturnPart(tool_name="probe", content="ok", tool_call_id="c1")]),
        ModelResponse(parts=[TextPart(content="done1")]),
        ModelRequest(parts=[UserPromptPart(content="turn2")]),
        ModelResponse(parts=[TextPart(content="done2")]),
    ]
    # Asking for max 3 messages must NOT cut in the middle of Turn 1's ToolReturnPart;
    # it snaps forward cleanly to Turn 2's UserPromptPart!
    trimmed = trim_history_window(history, max_messages=3)
    assert len(trimmed) == 2
    assert isinstance(trimmed[0], ModelRequest)
    assert isinstance(trimmed[0].parts[0], UserPromptPart)
    assert trimmed[0].parts[0].content == "turn2"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["goldfish", "enactment"])
async def test_agent_actor_enactment_vs_goldfish_reply_restoration(tmp_path: Path, mode: str) -> None:
    proto = _consult_protocol()
    eng, recs = _start_enactment(proto, task_id="T-1")
    store = MemoryStore(tmp_path / "sessions")
    directory = RoleDirectory()
    directory.register(
        "Consult/advisor",
        RoleCard(summary="Domain advisor.", when_to_message="Ask when blocked.", read_only=True),
    )

    def read_note(topic: str) -> str:
        return f"TURN1_NOTE_{topic}"

    toolset: FunctionToolset[Any] = FunctionToolset([read_note])
    seen_turn1: list[str] = []
    seen_turn2: list[str] = []
    seen_resumed: list[bool] = []
    calls = 0

    def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        flat = "\n".join(
            part.content
            for m in messages
            if isinstance(m, ModelRequest)
            for part in m.parts
            if isinstance(part, (UserPromptPart, ToolReturnPart)) and isinstance(part.content, str)
        )
        if calls == 1:
            seen_turn1.append(flat)
            return ModelResponse(parts=[ToolCallPart(tool_name="read_note", args={"topic": "alpha"}, tool_call_id="t1")])
        if calls == 2:
            return ModelResponse(parts=[TextPart(content="Need advisor input.")])
        if calls == 3:
            return ModelResponse(parts=[TextPart(content=json.dumps({"decision": {"message": "Ask", "out": {"question": "What rule?"}}}))])
        if calls == 4:
            seen_turn2.append(flat)
            return ModelResponse(parts=[TextPart(content="Got answer, finishing.")])
        return ModelResponse(parts=[TextPart(content=json.dumps({"decision": {"message": "DoneAfterAsk", "out": {"result": "fixed"}}}))])

    class SpyActor(AgentActor):
        async def work(self, context: TurnContext) -> list[ModelMessage]:
            seen_resumed.append(context.resumed)
            return await super().work(context)

        async def work_with_history(self, context: TurnContext, prior_history: Any) -> list[ModelMessage]:
            seen_resumed.append(context.resumed)
            return await super().work_with_history(context, prior_history)

    actor = SpyActor(
        proto,
        FunctionModel(fake_model),
        memory=mode,  # type: ignore[arg-type]
        memory_store=store,
        toolsets=[toolset],
        capabilities=[PeerDirectoryCapability(directory)],
        limits=UsageLimits(request_limit=6),
    )

    tx1 = await actor(
        {"protocol": proto.content_hash, "role": "worker", "record": recs["worker"], "templates": eng.enabled(recs["worker"], "worker")}
    )
    assert tx1["message"] == "Ask"
    assert "`Consult/advisor`" in seen_turn1[0]

    # Deliver Ask -> Reply -> worker
    wout = eng.decide(recs["worker"], tx1)
    recs["worker"] = eng.apply(recs["worker"], wout)
    recs["advisor"] = eng.apply(recs["advisor"], eng.receive(recs["advisor"], eng.sent_message(wout)))
    reply_tx = Engine.fill(eng.enabled(recs["advisor"], "advisor")[0], {"answer": "Use rule B"})
    aout = eng.decide(recs["advisor"], reply_tx)
    recs["advisor"] = eng.apply(recs["advisor"], aout)
    recs["worker"] = eng.apply(recs["worker"], eng.receive(recs["worker"], eng.sent_message(aout)))

    tx2 = await actor(
        {"protocol": proto.content_hash, "role": "worker", "record": recs["worker"], "templates": eng.enabled(recs["worker"], "worker")}
    )
    assert tx2["message"] == "DoneAfterAsk"
    assert "Use rule B" in seen_turn2[0]
    # Advisor disappears from peer block once Ask is no longer enabled.
    assert "Peer Roles You Can Message" not in seen_turn2[0].split("A protocol reply")[-1]
    if mode == "enactment":
        assert seen_resumed == [False, True]
        assert "TURN1_NOTE_alpha" in seen_turn2[0]
    else:
        assert seen_resumed == [False, False]
        assert "TURN1_NOTE_alpha" not in seen_turn2[0]

    # Enactment memory is cleared on terminal DoneAfterAsk.
    ekey = MemoryStore.enactment_key(proto.content_hash, "worker", {"taskId": "T-1"})
    assert store.load(ekey) == []


@pytest.mark.asyncio
async def test_agent_actor_elephant_memory_persists_across_enactments_with_compactor_and_session_scope(tmp_path: Path) -> None:
    proto = _consult_protocol()
    store = MemoryStore(tmp_path / "sessions")
    compactor_calls: list[int] = []

    async def compact(messages: Any, context: TurnContext) -> list[ModelMessage]:
        compactor_calls.append(len(messages))
        # Distill history into a single compact synthetic exchange carrying discovered facts.
        joined = " | ".join(
            part.content
            for m in messages
            if isinstance(m, ModelRequest)
            for part in m.parts
            if isinstance(part, ToolReturnPart) and isinstance(part.content, str)
        )
        return [
            ModelRequest(parts=[UserPromptPart(content="Compacted elephant memory")]),
            ModelResponse(parts=[TextPart(content=f"REMEMBERED: {joined}")]),
        ]

    def probe(label: str) -> str:
        return f"FACT_{label}"

    toolset: FunctionToolset[Any] = FunctionToolset([probe])
    seen_prompts: list[str] = []
    step = 0

    def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal step
        step += 1
        flat = "\n".join(
            part.content
            for m in messages
            for part in m.parts
            if isinstance(part, (UserPromptPart, ToolReturnPart, TextPart)) and isinstance(part.content, str)
        )
        # Enactment 1 (proj-a, T-1): probe FACT_DAY1, emit Done.
        if step == 1:
            return ModelResponse(parts=[ToolCallPart(tool_name="probe", args={"label": "DAY1"}, tool_call_id="p1")])
        if step == 2:
            return ModelResponse(parts=[TextPart(content="Finished day 1.")])
        if step == 3:
            return ModelResponse(parts=[TextPart(content=json.dumps({"decision": {"message": "Done", "out": {"result": "d1"}}}))])
        # Enactment 2 (proj-a, T-2): should see compacted REMEMBERED: FACT_DAY1!
        if step == 4:
            seen_prompts.append(flat)
            return ModelResponse(parts=[TextPart(content="Used memory on day 2.")])
        if step == 5:
            return ModelResponse(parts=[TextPart(content=json.dumps({"decision": {"message": "Done", "out": {"result": "d2"}}}))])
        # Enactment 3 (proj-b, T-3): isolated session -> must NOT see FACT_DAY1!
        if step == 6:
            seen_prompts.append(flat)
            return ModelResponse(parts=[TextPart(content="Fresh session for proj-b.")])
        return ModelResponse(parts=[TextPart(content=json.dumps({"decision": {"message": "Done", "out": {"result": "d3"}}}))])

    actor = AgentActor(
        proto,
        FunctionModel(fake_model),
        memory="elephant",
        memory_store=store,
        session_field="projectId",
        compactor=compact,
        toolsets=[toolset],
        limits=UsageLimits(request_limit=4),
    )

    eng1, recs1 = _start_enactment(proto, task_id="T-1", project_id="proj-a", brief="Day 1")
    tx1 = await actor({"protocol": proto.content_hash, "role": "worker", "record": recs1["worker"], "templates": eng1.enabled(recs1["worker"], "worker")})
    assert tx1["message"] == "Done"
    assert len(compactor_calls) == 1

    eng2, recs2 = _start_enactment(proto, task_id="T-2", project_id="proj-a", brief="Day 2")
    tx2 = await actor({"protocol": proto.content_hash, "role": "worker", "record": recs2["worker"], "templates": eng2.enabled(recs2["worker"], "worker")})
    assert tx2["message"] == "Done"
    assert "REMEMBERED: FACT_DAY1" in seen_prompts[0]

    eng3, recs3 = _start_enactment(proto, task_id="T-3", project_id="proj-b", brief="Other project")
    tx3 = await actor({"protocol": proto.content_hash, "role": "worker", "record": recs3["worker"], "templates": eng3.enabled(recs3["worker"], "worker")})
    assert tx3["message"] == "Done"
    assert "REMEMBERED: FACT_DAY1" not in seen_prompts[1]


def test_role_directory_fingerprint_and_coercion() -> None:
    proto = _consult_protocol()
    directory = RoleDirectory()
    directory.register("Consult/advisor", "Quick string card")
    assert directory.get("Consult/advisor") == RoleCard(summary="Quick string card")
    fp1 = directory.fingerprint_for(proto, "Consult/worker")
    directory.register("Consult/advisor", RoleCard(summary="Updated advisor card", when_to_message="When stuck", read_only=True))
    fp2 = directory.fingerprint_for(proto, "Consult/worker")
    assert fp1 != fp2
