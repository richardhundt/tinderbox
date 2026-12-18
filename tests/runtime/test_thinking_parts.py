"""Tests for ``ModelConfig.thinking_parts`` and ``thinking_field`` on OpenAI-compatible endpoints."""

from __future__ import annotations

import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ThinkingPart, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.openai import OpenAIChatModel

from tinderbox.runtime.plugin import AgentConfig, AgentRole, ModelConfig

MSGS = [
    ModelRequest(parts=[UserPromptPart(content="hi")]),
    ModelResponse(parts=[ThinkingPart(content="thought"), TextPart(content="hello")]),
    ModelRequest(parts=[UserPromptPart(content="next")]),
]


@pytest.mark.asyncio
async def test_openai_model_thinking_parts_field_tags_and_false() -> None:
    params = ModelRequestParameters()

    # Default (None) keeps Pydantic AI's default inline <think> tags (never drops silently).
    m_def = AgentRole(AgentConfig(role="P/a", model=ModelConfig(name="qwen", url="http://localhost:8000/v1"))).model()
    assert isinstance(m_def, OpenAIChatModel)
    out_def = await m_def._map_messages(MSGS, params)
    assert "<think>" in out_def[1]["content"]

    # Explicit "field" sends native reasoning_content field back.
    m_fld = AgentRole(
        AgentConfig(role="P/a", model=ModelConfig(name="qwen", url="http://localhost:8000/v1", thinking_parts="field"))
    ).model()
    assert isinstance(m_fld, OpenAIChatModel)
    out_fld = await m_fld._map_messages(MSGS, params)
    assert out_fld[1]["reasoning_content"] == "thought"
    assert out_fld[1]["content"] == "hello"

    # Custom thinking_field name works cleanly.
    m_custom = AgentRole(
        AgentConfig(
            role="P/a",
            model=ModelConfig(
                name="qwen",
                url="http://localhost:8000/v1",
                thinking_parts="field",
                thinking_field="reasoning",
            ),
        )
    ).model()
    assert isinstance(m_custom, OpenAIChatModel)
    out_custom = await m_custom._map_messages(MSGS, params)
    assert out_custom[1]["reasoning"] == "thought"

    # Explicit False omits thinking parts.
    m_off = AgentRole(
        AgentConfig(role="P/a", model=ModelConfig(name="qwen", url="http://localhost:8000/v1", thinking_parts=False))
    ).model()
    assert isinstance(m_off, OpenAIChatModel)
    out_off = await m_off._map_messages(MSGS, params)
    assert "reasoning_content" not in out_off[1]
    assert "<think>" not in (out_off[1].get("content") or "")
