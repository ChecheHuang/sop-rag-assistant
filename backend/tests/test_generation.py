from datetime import date

import pytest

from sop_rag.adapters.llm import LlmError
from sop_rag.config import Settings
from sop_rag.domain.tools import TOOL_SPECS, ModelTurn, ToolCall, ToolOutcome
from sop_rag.services.agent import build_agent_chat
from sop_rag.services.generation import build_generator, model_name


def settings(**overrides):
    # _env_file=None：不讀開發者本機的 backend/.env，測試結果才不會因人而異
    return Settings(_env_file=None, anthropic_api_key="", gemini_api_key="", **overrides)


def agent_chat(*, provider, user):
    return build_agent_chat(
        settings=settings(llm_provider=provider),
        user=user,
        specs=TOOL_SPECS,
        today=date(2026, 12, 16),
    )


@pytest.mark.parametrize(
    ("provider", "message"),
    [("claude", "ANTHROPIC_API_KEY"), ("gemini", "GEMINI_API_KEY")],
)
def test_missing_key_raises_provider_specific_error(provider, message, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    generate = build_generator(settings(llm_provider=provider))

    with pytest.raises(LlmError, match=message):
        list(generate("問題"))


def test_model_name_follows_provider():
    assert model_name(settings(llm_provider="claude")) == "claude-haiku-5-5"
    assert model_name(settings(llm_provider="gemini", gemini_model="g-test")) == "g-test"


@pytest.mark.parametrize(
    ("provider", "message"),
    [("claude", "ANTHROPIC_API_KEY"), ("gemini", "GEMINI_API_KEY")],
)
def test_agent_chat_without_key_raises_provider_specific_error(
    provider, message, monkeypatch, engineer
):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    chat = agent_chat(provider=provider, user=engineer)

    with pytest.raises(LlmError, match=message):
        list(chat.stream_turn(chat.start("問題")))


@pytest.mark.parametrize("provider", ["claude", "gemini"])
def test_agent_chat_appends_model_turn_then_all_tool_results(provider, engineer):
    chat = agent_chat(provider=provider, user=engineer)
    history = chat.start("問題")
    calls = [ToolCall(id=f"c{n}", name="find_work_orders", arguments={}) for n in (1, 2)]
    outcomes = [
        ToolOutcome(call=calls[0], content="沒有符合條件的維修單。"),
        ToolOutcome(call=calls[1], content="引數不正確", is_error=True),
    ]

    extended = chat.extend(
        history=history,
        turn=ModelTurn(tool_calls=tuple(calls), message="模型訊息"),
        outcomes=outcomes,
    )

    # 原本的紀錄不被修改；模型那一輪原樣接回去，兩個工具結果放在同一則訊息
    assert len(history) == 1
    assert extended[:2] == [history[0], "模型訊息"]
    assert len(extended) == 3
