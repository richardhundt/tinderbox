"""Tests for harness provenance (`harness_hash`), AG-UI `usage` rollups, and `AgentConfig.capabilities`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import runtime_data
from charter.model.protocol import Protocol
from firebox import BadEntry, Entry, Kernel, NotActive, plugins
from pydantic_ai.capabilities import AbstractCapability

from tinderbox.actors import HARNESS, USAGE, AgentActor, Prompts, TurnContext
from tinderbox.log import Log
from tinderbox.runtime import Recorder, Runtime, Toolsets
from tinderbox.runtime.plugin import AgentConfig, AgentRole

from runtime_data import Support, done, until

SEEN_REQUESTS: list[str] = []


@dataclass
class RecordingCapability(AbstractCapability[TurnContext]):
    """Simple Pydantic AI capability that records every model request it intercepts."""

    tag: str = "rec"

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        SEEN_REQUESTS.append(f"{self.tag}:{ctx.deps.turn['role']}")
        return request_context


def not_a_capability() -> str:
    return "plain string"


def _deployment(support_config: dict[str, Any], *extra: Entry) -> list[Entry]:
    return [
        Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
        Entry(id="state", name="sqlite-state", config={"file": "desk.state"}),
        Entry(id="runtime", name="runtime_data:QuickRuntime", config={"protocols": [str(runtime_data.DOCUMENT)]}),
        *(Entry(id=role, name="function", config={"role": f"Refund/{role}", "function": f"runtime_data:{role}"}) for role in ("customer", "carrier", "payments", "finance")),
        Entry(id="support", name="runtime_data:ScriptedSupport", config={"role": "Refund/support", "model": {"name": "scripted"}, **support_config}),
        Entry(id="stock", name="runtime_data:Offers", config={"roles": ["Refund/support"]}),
        Entry(id="trajectory", name="trajectory", config={"file": "desk.trajectories"}),
        *extra,
    ]


async def test_harness_and_usage_events_roll_up_into_run_outcome(tmp_path: Path) -> None:
    """AgentRole emits CUSTOM harness + usage events and Recorder rolls harness_hash and summed usage into Run.outcome."""
    SEEN_REQUESTS.clear()
    runtime_data.SUPPORT = Support()
    begin = Entry(id="begin", name="runtime_data:Begin", config={"returns": 1})
    entries = _deployment({"capabilities": [f"{__name__}:RecordingCapability"]}, begin)

    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        log, runtime, recorder = kernel.get(Log), kernel.get(Runtime), kernel.get(Recorder)
        protocol = runtime.role("Refund/support")[0]
        await until(lambda: done(protocol, log) == ["R-1"])

        approve, refund = recorder.runs("Refund/support", {"returnId": "R-1"})
        # Custom capability intercepted model requests during both work and decide steps.
        assert len(SEEN_REQUESTS) >= 4 and all(entry == "rec:support" for entry in SEEN_REQUESTS)

        for run in (approve, refund):
            custom = [e.event for e in run.events if e.event["type"] == "CUSTOM"]
            harness_events = [e for e in custom if e["name"] == HARNESS]
            usage_events = [e for e in custom if e["name"] == USAGE]
            assert len(harness_events) == 1
            assert [u["value"]["step"] for u in usage_events] == ["work", "decide"]

            harness_hash = harness_events[0]["value"]["harness_hash"]
            assert harness_hash.startswith("sha256:") and len(harness_hash) == len("sha256:") + 64
            assert harness_events[0]["value"]["capabilities"] == [f"{__name__}:RecordingCapability"]

            # Recorder rolled harness_hash and summed usage directly into Run.outcome.
            assert run.outcome is not None
            assert run.outcome["harness_hash"] == harness_hash
            usage = run.outcome["usage"]
            assert usage["requests"] == sum(u["value"]["requests"] for u in usage_events)
            assert usage["tool_calls"] == sum(u["value"]["tool_calls"] for u in usage_events)
            assert usage["requests"] >= 2

        # Identical harness configuration yields the exact same harness_hash across turns.
        assert approve.outcome is not None and refund.outcome is not None
        assert approve.outcome["harness_hash"] == refund.outcome["harness_hash"]


async def test_harness_hash_changes_with_prompts_capabilities_and_toolset_fingerprints(tmp_path: Path) -> None:
    """Changing prompts, brief, capabilities, or offered toolset fingerprints produces a distinct harness_hash."""
    entries = _deployment({})
    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        toolsets = kernel.get(Toolsets)
        role_plugin = kernel.plugins["support"]
        assert isinstance(role_plugin, AgentRole)
        prompts_a = Prompts()
        prompts_b = Prompts(templates={"work": "Inspect tools carefully and concisely."})

        meta_base = role_plugin.harness_metadata(toolsets, prompts_a)
        meta_same = role_plugin.harness_metadata(toolsets, prompts_a)
        meta_prompt_diff = role_plugin.harness_metadata(toolsets, prompts_b)
        assert meta_base["harness_hash"] == meta_same["harness_hash"]
        assert meta_base["harness_hash"] != meta_prompt_diff["harness_hash"]

        # Offering a toolset with a fingerprint (e.g. SkillsPlugin) updates harness_hash on the fly.
        from pydantic_ai.toolsets import FunctionToolset

        with toolsets.offer(["Refund/support"], FunctionToolset([]), fingerprint="skills:sha256:aaa"):
            meta_skills_1 = role_plugin.harness_metadata(toolsets, prompts_a)
        with toolsets.offer(["Refund/support"], FunctionToolset([]), fingerprint="skills:sha256:bbb"):
            meta_skills_2 = role_plugin.harness_metadata(toolsets, prompts_a)

        assert meta_skills_1["harness_hash"] != meta_base["harness_hash"]
        assert meta_skills_1["harness_hash"] != meta_skills_2["harness_hash"]
        assert meta_skills_1["toolsets"] == ["skills:sha256:aaa"]
        assert toolsets.fingerprints("Refund/support") == []


async def test_invalid_capability_config_fails_mount(tmp_path: Path) -> None:
    """Configuring a non-AbstractCapability path in AgentConfig.capabilities raises BadEntry at mount."""
    entries = _deployment({"capabilities": [f"{__name__}:not_a_capability"]})
    with pytest.raises(NotActive, match="is not an AbstractCapability"):
        await Kernel(plugins(entries), root=tmp_path).start(strict=True)
