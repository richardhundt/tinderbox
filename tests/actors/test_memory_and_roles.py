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
    can_continue_enactment,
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
    seen_turn2_prompt: list[str] = []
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
            last_req = [m for m in messages if isinstance(m, ModelRequest)][-1]
            seen_turn2_prompt.append(
                "\n".join(p.content for p in last_req.parts if isinstance(p, UserPromptPart) and isinstance(p.content, str))
            )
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
    assert "Peer Roles You Can Message" not in seen_turn2_prompt[0]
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


@pytest.mark.asyncio
async def test_explicit_message_tools_yield_mid_work_skip_decide_and_resume_cleanly(tmp_path: Path) -> None:
    """Explicitly allowed `message_tools=['Ask']` exposes ONLY `send_Ask` during `work`,
    runs parallel regular tools first (`sequential=True`), immediately yields a valid Charter
    transaction skipping Phase 2 `decide`, persists valid closed history in `MemoryStore`,
    and keeps resumed turn + Phase 2 `decide` tool schemas valid via `_HistoricalClosedToolset`."""
    proto = _consult_protocol()
    store = MemoryStore(tmp_path / "sessions")
    engine, recs = _start_enactment(proto, task_id="MT-1")

    regular_ran: list[str] = []

    def inspect_code(sym: str) -> str:
        regular_ran.append(sym)
        return f"FOUND_{sym}"

    toolset: FunctionToolset[Any] = FunctionToolset([inspect_code])
    observed_steps: list[str] = []
    seen_tools: list[tuple[list[str], list[str]]] = []
    step = 0

    def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal step
        step += 1
        seen_tools.append(([t.name for t in info.function_tools], [t.name for t in info.output_tools]))
        # Turn 1 step 1: invoke regular tool + allowed message tool `send_Ask` in parallel!
        if step == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart(tool_name="inspect_code", args={"sym": "Alpha"}, tool_call_id="r1"),
                    ToolCallPart(tool_name="send_Ask", args={"question": "Does Beta mirror Alpha?"}, tool_call_id="m1"),
                ]
            )
        # Turn 2 (resumed after Answer): `send_Ask` is no longer enabled, so it is closed in function_tools;
        # respond with plain text -> falls through to Phase 2 decide!
        if step == 2:
            return ModelResponse(parts=[TextPart(content="Both Alpha and Beta handled.")])
        # Turn 2 Phase 2 decide: emit DoneAfterAsk
        return ModelResponse(
            parts=[TextPart(content=json.dumps({"decision": {"message": "DoneAfterAsk", "out": {"result": "updated both"}}}))]
        )

    def _obs(turn: Any, ev: dict[str, Any]) -> None:
        if ev.get("type") == "STEP_STARTED":
            observed_steps.append(str(ev.get("stepName")))

    actor = AgentActor(
        proto,
        FunctionModel(fake_model),
        instructions={"Ask": "Ask the advisor a focused question.", "Ask.question": "Concrete question to answer."},
        memory="enactment",
        memory_store=store,
        toolsets=[toolset],
        message_tools=["Ask"],
        observe=_obs,
        limits=UsageLimits(request_limit=5),
    )

    # Turn 1: `send_Ask` yields mid-work -> NO Phase 2 `decide` step!
    turn1 = {"protocol": proto.content_hash, "role": "worker", "record": recs["worker"], "templates": engine.enabled(recs["worker"], "worker")}
    tx1 = await actor(turn1)
    assert tx1["message"] == "Ask"
    assert tx1["out"] == {"question": "Does Beta mirror Alpha?"}
    assert regular_ran == ["Alpha"]
    assert observed_steps == ["work"]
    # Only `send_Ask` (explicitly allowed) was exposed as an output tool — NOT `send_Done`!
    assert seen_tools[0][1] == ["send_Ask"]

    # Deliver Ask -> Reply in Charter
    d_ask = engine.decide(recs["worker"], tx1)
    assert d_ask["outcome"] == "accepted"
    s_ask = engine.sent_message(d_ask)
    recs["worker"] = engine.apply(recs["worker"], d_ask)
    recs["advisor"] = engine.apply(recs["advisor"], engine.receive(recs["advisor"], s_ask))
    ans_tpl = next(t for t in engine.enabled(recs["advisor"], "advisor") if t["message"] == "Reply")
    d_ans = engine.decide(recs["advisor"], Engine.fill(ans_tpl, {"answer": "Yes, Beta mirrors Alpha."}))
    recs["worker"] = engine.apply(recs["worker"], engine.receive(recs["worker"], engine.sent_message(d_ans)))

    # Turn 2: resumed after Reply! Plain text falls through to Phase 2 decide; historical `send_Ask` stays schema-valid.
    turn2 = {"protocol": proto.content_hash, "role": "worker", "record": recs["worker"], "templates": engine.enabled(recs["worker"], "worker")}
    tx2 = await actor(turn2)
    assert tx2["message"] == "DoneAfterAsk"
    assert tx2["out"] == {"result": "updated both"}
    assert observed_steps == ["work", "work", "decide"]
    assert "send_Ask" in seen_tools[1][0]  # closed historical tool kept in function_tools
    assert seen_tools[1][1] == []  # Ask no longer enabled
    assert "send_Ask" in seen_tools[2][0]  # closed historical tool also kept in Phase 2 decide!


def test_agent_config_message_tools_affects_harness_hash() -> None:
    from tinderbox.actors.prompts import Prompts
    from tinderbox.runtime.plugin import AgentConfig, AgentRole, ModelConfig

    class _StubToolsets:
        def fingerprints(self, role: str) -> list[dict[str, str]]:
            return []

    base_cfg = AgentConfig(role="Consult/worker", model=ModelConfig(name="test-model"))
    with_mt_cfg = AgentConfig(role="Consult/worker", model=ModelConfig(name="test-model"), message_tools=["Ask"])
    ts: Any = _StubToolsets()
    prompts = Prompts()
    m1 = AgentRole(base_cfg).harness_metadata(ts, prompts)
    m2 = AgentRole(with_mt_cfg).harness_metadata(ts, prompts)
    assert m1["harness_hash"] != m2["harness_hash"]


NOTIFY_CHARTER = """
protocol Notify {
  roles {
    lead: Agent;
    worker: Agent;
    channel: Agent;
  }
  bindings {
    taskId: String @key;
    postId: String @key;
    brief: String;
    note: String @private;
    result: String;
  }
  messages {
    lead -> worker.Assign {
      out taskId;
      out brief;
    }
    worker -> channel.Post {
      in taskId;
      in brief;
      out postId;
      out note;
      nil result;
    }
    worker -> lead.Done {
      in taskId;
      in brief;
      out result;
    }
  }
}
"""

MULTIHOP_CHARTER = """
protocol MultiHop {
  roles {
    lead: Agent;
    worker: Agent;
    router: Agent;
    advisor: Agent;
  }
  bindings {
    taskId: String @key;
    brief: String;
    reqId: String @private;
    ticketId: String @private;
    answer: String @private;
    result: String;
  }
  messages {
    lead -> worker.Assign {
      out taskId;
      out brief;
    }
    worker -> router.Request {
      in taskId;
      in brief;
      out reqId;
      nil result;
    }
    router -> advisor.Forward {
      in taskId;
      in reqId;
      out ticketId;
    }
    advisor -> worker.Reply {
      in taskId;
      in ticketId;
      out answer;
    }
    worker -> lead.Done {
      in taskId;
      in brief;
      in answer;
      out result;
    }
  }
}
"""


def test_can_continue_enactment_covers_immediate_sends_multihop_and_terminal() -> None:
    # 1. Consult: direct reply vs terminal states.
    consult = _consult_protocol()
    eng, recs = _start_enactment(consult, task_id="C-1")
    assert can_continue_enactment(consult, "Consult/lead", recs["lead"], engine=eng) is False

    ask_tpl = next(t for t in eng.enabled(recs["worker"], "worker") if t["message"] == "Ask")
    ask_out = eng.decide(recs["worker"], Engine.fill(ask_tpl, {"question": "Q?"}))
    w_after_ask = eng.apply(recs["worker"], ask_out)
    assert can_continue_enactment(consult, "Consult/worker", w_after_ask, engine=eng) is True

    adv_rec = eng.apply(recs["advisor"], eng.receive(recs["advisor"], eng.sent_message(ask_out)))
    rep_out = eng.decide(adv_rec, Engine.fill(eng.enabled(adv_rec, "advisor")[0], {"answer": "A!"}))
    adv_after_rep = eng.apply(adv_rec, rep_out)
    assert can_continue_enactment(consult, "Consult/advisor", adv_after_rep, engine=eng) is False

    w_after_rep = eng.apply(w_after_ask, eng.receive(w_after_ask, eng.sent_message(rep_out)))
    done_after_out = eng.decide(w_after_rep, Engine.fill(eng.enabled(w_after_rep, "worker")[0], {"result": "ok"}))
    w_after_done = eng.apply(w_after_rep, done_after_out)
    assert can_continue_enactment(consult, "Consult/worker", w_after_done, engine=eng) is False

    # 2. One-way always-enabled channel Post (no Reply/Receipt in protocol): stays True until Done.
    notify = Compiler().compile(parse_charter(NOTIFY_CHARTER), source=NOTIFY_CHARTER)["Notify"]
    n_eng = Engine(notify)
    n_lead = n_eng.initial_record({})
    n_assign = n_eng.decide(n_lead, Engine.fill(n_eng.enabled(n_lead, "lead")[0], {"taskId": "N-1", "brief": "Ship"}))
    n_worker = n_eng.apply(n_eng.initial_record({}), n_eng.receive(n_eng.initial_record({}), n_eng.sent_message(n_assign)))
    assert expects_reply(notify, "Notify/worker", "Post") is False

    post_tpl = next(t for t in n_eng.enabled(n_worker, "worker") if t["message"] == "Post")
    n_worker = n_eng.apply(n_worker, n_eng.decide(n_worker, Engine.fill(post_tpl, {"postId": "p1", "note": "step 1"})))
    assert can_continue_enactment(notify, "Notify/worker", n_worker, engine=n_eng) is True

    done_tpl = next(t for t in n_eng.enabled(n_worker, "worker") if t["message"] == "Done")
    n_worker = n_eng.apply(n_worker, n_eng.decide(n_worker, Engine.fill(done_tpl, {"result": "shipped"})))
    assert can_continue_enactment(notify, "Notify/worker", n_worker, engine=n_eng) is False

    # 3. Multi-hop reply where Reply reads an intermediary parameter rather than worker's direct out param.
    mh = Compiler().compile(parse_charter(MULTIHOP_CHARTER), source=MULTIHOP_CHARTER)["MultiHop"]
    m_eng = Engine(mh)
    m_lead = m_eng.initial_record({})
    m_assign = m_eng.decide(m_lead, Engine.fill(m_eng.enabled(m_lead, "lead")[0], {"taskId": "M-1", "brief": "Check"}))
    m_worker = m_eng.apply(m_eng.initial_record({}), m_eng.receive(m_eng.initial_record({}), m_eng.sent_message(m_assign)))
    assert expects_reply(mh, "MultiHop/worker", "Request") is False
    req_tpl = m_eng.enabled(m_worker, "worker")[0]
    m_worker = m_eng.apply(m_worker, m_eng.decide(m_worker, Engine.fill(req_tpl, {"reqId": "r1"})))
    assert can_continue_enactment(mh, "MultiHop/worker", m_worker, engine=m_eng) is True


@pytest.mark.asyncio
async def test_enactment_memory_preserves_history_across_one_way_posts_without_reply(tmp_path: Path) -> None:
    """In ``enactment`` mode, emitting a one-way notification that leaves the role with
    further enabled messages preserves private working history on immediate redispatch,
    does not falsely claim a protocol reply arrived, and clears memory on terminal Done."""
    proto = Compiler().compile(parse_charter(NOTIFY_CHARTER), source=NOTIFY_CHARTER)["Notify"]
    eng = Engine(proto)
    lead_rec = eng.initial_record({})
    assign_out = eng.decide(lead_rec, Engine.fill(eng.enabled(lead_rec, "lead")[0], {"taskId": "N-42", "brief": "Audit"}))
    worker_rec = eng.apply(eng.initial_record({}), eng.receive(eng.initial_record({}), eng.sent_message(assign_out)))

    store = MemoryStore(tmp_path / "sessions")

    def inspect_private(item: str) -> str:
        return f"PRIVATE_WORK_{item}"

    toolset: FunctionToolset[Any] = FunctionToolset([inspect_private])
    seen_history_turn2: list[str] = []
    seen_prompt_turn2: list[str] = []
    seen_history_turn3: list[str] = []
    seen_resumed: list[bool] = []
    step = 0

    def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal step
        step += 1
        flat = "\n".join(
            part.content
            for m in messages
            if isinstance(m, ModelRequest)
            for part in m.parts
            if isinstance(part, (UserPromptPart, ToolReturnPart)) and isinstance(part.content, str)
        )
        last_req = [m for m in messages if isinstance(m, ModelRequest)][-1]
        last_prompt = "\n".join(p.content for p in last_req.parts if isinstance(p, UserPromptPart) and isinstance(p.content, str))

        # Turn 1: private tool call -> one-way Post p1
        if step == 1:
            return ModelResponse(parts=[ToolCallPart(tool_name="inspect_private", args={"item": "ALPHA"}, tool_call_id="t1")])
        if step == 2:
            return ModelResponse(parts=[TextPart(content="Posting first status update.")])
        if step == 3:
            return ModelResponse(parts=[TextPart(content=json.dumps({"decision": {"message": "Post", "out": {"postId": "p1", "note": "found alpha"}}}))])
        # Turn 2 (immediate redispatch, NO incoming message): private tool call -> second one-way Post p2
        if step == 4:
            seen_history_turn2.append(flat)
            seen_prompt_turn2.append(last_prompt)
            return ModelResponse(parts=[ToolCallPart(tool_name="inspect_private", args={"item": "BETA"}, tool_call_id="t2")])
        if step == 5:
            return ModelResponse(parts=[TextPart(content="Posting second status update.")])
        if step == 6:
            return ModelResponse(parts=[TextPart(content=json.dumps({"decision": {"message": "Post", "out": {"postId": "p2", "note": "found beta"}}}))])
        # Turn 3 (immediate redispatch again): emit terminal Done
        if step == 7:
            seen_history_turn3.append(flat)
            return ModelResponse(parts=[TextPart(content="All checks complete.")])
        return ModelResponse(parts=[TextPart(content=json.dumps({"decision": {"message": "Done", "out": {"result": "audited alpha+beta"}}}))])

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
        memory="enactment",
        memory_store=store,
        toolsets=[toolset],
        limits=UsageLimits(request_limit=5),
    )

    ekey = MemoryStore.enactment_key(proto.content_hash, "worker", {"taskId": "N-42"})

    # Turn 1: one-way Post p1 -> memory MUST persist.
    tx1 = await actor({"protocol": proto.content_hash, "role": "worker", "record": worker_rec, "templates": eng.enabled(worker_rec, "worker")})
    assert tx1["message"] == "Post"
    assert store.load(ekey) != []
    worker_rec = eng.apply(worker_rec, eng.decide(worker_rec, tx1))

    # Turn 2: immediate redispatch with no reply -> history restored, prompt does not falsely claim a reply arrived.
    tx2 = await actor({"protocol": proto.content_hash, "role": "worker", "record": worker_rec, "templates": eng.enabled(worker_rec, "worker")})
    assert tx2["message"] == "Post"
    assert "PRIVATE_WORK_ALPHA" in seen_history_turn2[0]
    assert "protocol reply has arrived" not in seen_prompt_turn2[0].lower()
    assert store.load(ekey) != []
    worker_rec = eng.apply(worker_rec, eng.decide(worker_rec, tx2))

    # Turn 3: immediate redispatch again -> sees both Turn 1 and Turn 2 private work, then Done clears memory.
    tx3 = await actor({"protocol": proto.content_hash, "role": "worker", "record": worker_rec, "templates": eng.enabled(worker_rec, "worker")})
    assert tx3["message"] == "Done"
    assert seen_resumed == [False, True, True]
    assert "PRIVATE_WORK_ALPHA" in seen_history_turn3[0]
    assert "PRIVATE_WORK_BETA" in seen_history_turn3[0]
    assert store.load(ekey) == []


@pytest.mark.asyncio
async def test_calling_historical_closed_message_tool_returns_closed_feedback_and_recovers(tmp_path: Path) -> None:
    """When a resumed turn invokes a previously yielded message tool that is now closed
    in ``_HistoricalClosedToolset``, argument validation succeeds, the model receives the
    standard closed-tool retry feedback, and both ``work`` and ``decide`` recover cleanly."""
    proto = _consult_protocol()
    store = MemoryStore(tmp_path / "sessions")
    engine, recs = _start_enactment(proto, task_id="MT-CLOSED")

    seen_retry_prompts: list[str] = []
    step = 0

    def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal step
        step += 1
        # Collect closed-tool retry feedback sent back after invoking a closed historical tool.
        last_req = [m for m in messages if isinstance(m, ModelRequest)][-1]
        for part in last_req.parts:
            if isinstance(part, ToolReturnPart) and isinstance(part.content, str) and "tools are closed" in part.content.lower():
                seen_retry_prompts.append(part.content)

        # Turn 1: yield send_Ask mid-work.
        if step == 1:
            return ModelResponse(
                parts=[ToolCallPart(tool_name="send_Ask", args={"question": "First question?"}, tool_call_id="m1")]
            )
        # Turn 2 (work): model mistakenly calls now-closed historical send_Ask.
        if step == 2:
            return ModelResponse(
                parts=[ToolCallPart(tool_name="send_Ask", args={"question": "Stale follow-up?"}, tool_call_id="m2")]
            )
        # Turn 2 (work, after closed-tool retry feedback): finish work in plain text -> enters decide.
        if step == 3:
            return ModelResponse(parts=[TextPart(content="Understood, ready to decide.")])
        # Turn 2 (decide): model again tries closed send_Ask, receives retry feedback, then emits DoneAfterAsk.
        if step == 4:
            return ModelResponse(
                parts=[ToolCallPart(tool_name="send_Ask", args={"question": "Stale in decide?"}, tool_call_id="m3")]
            )
        return ModelResponse(
            parts=[TextPart(content=json.dumps({"decision": {"message": "DoneAfterAsk", "out": {"result": "recovered"}}}))]
        )

    actor = AgentActor(
        proto,
        FunctionModel(fake_model),
        memory="enactment",
        memory_store=store,
        message_tools=["Ask"],
        limits=UsageLimits(request_limit=6),
    )

    turn1 = {"protocol": proto.content_hash, "role": "worker", "record": recs["worker"], "templates": engine.enabled(recs["worker"], "worker")}
    tx1 = await actor(turn1)
    assert tx1["message"] == "Ask"

    # Deliver Ask -> Reply so Turn 2 no longer has Ask enabled.
    d_ask = engine.decide(recs["worker"], tx1)
    recs["worker"] = engine.apply(recs["worker"], d_ask)
    recs["advisor"] = engine.apply(recs["advisor"], engine.receive(recs["advisor"], engine.sent_message(d_ask)))
    ans_tpl = next(t for t in engine.enabled(recs["advisor"], "advisor") if t["message"] == "Reply")
    d_ans = engine.decide(recs["advisor"], Engine.fill(ans_tpl, {"answer": "Use rule B."}))
    recs["worker"] = engine.apply(recs["worker"], engine.receive(recs["worker"], engine.sent_message(d_ans)))

    turn2 = {"protocol": proto.content_hash, "role": "worker", "record": recs["worker"], "templates": engine.enabled(recs["worker"], "worker")}
    tx2 = await actor(turn2)
    assert tx2["message"] == "DoneAfterAsk"
    assert tx2["out"] == {"result": "recovered"}
    assert len(seen_retry_prompts) >= 2
