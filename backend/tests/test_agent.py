"""助理迴圈的測試：假的模型（照劇本回應）與假的工具，不需要資料庫或 API 金鑰。"""

import pytest

from sop_rag.adapters.llm import LlmError
from sop_rag.domain.events import (
    AgentToolStep,
    AnswerCitations,
    AnswerDelta,
    LlmFinished,
    LlmStarted,
)
from sop_rag.domain.retrieval import Hit
from sop_rag.domain.tools import ModelTurn, TokenUsage, ToolCall
from sop_rag.services.agent import AgentChat, run_agent
from sop_rag.services.tools import ToolResult

HIT = Hit(
    chunk_id=7,
    document_id=1,
    filename="設備保養SOP.pdf",
    content="發現異常應立即停機",
    source={"page": 2},
    score=0.8,
)
SEARCH = ToolCall(id="c1", name="search_documents", arguments={"query": "主軸異音"})
CREATE = ToolCall(id="c2", name="create_work_order", arguments={"machine_id": "CNC-A02"})


USAGE = TokenUsage(input_tokens=100, output_tokens=20)


def visible(events):
    """只留使用者看得到的事件，去掉給問答紀錄用的 LLM 呼叫起訖。"""
    return [e for e in events if not isinstance(e, LlmStarted | LlmFinished)]


def scripted_chat(turns):
    """每一輪照劇本送出（文字片段…, 工具呼叫）；順便記下每一輪看到的對話紀錄。"""
    remaining = iter(turns)
    seen = []

    def stream_turn(history):
        seen.append(list(history))
        texts, calls = next(remaining)
        yield from texts
        yield ModelTurn(tool_calls=tuple(calls), message=("assistant", calls), usage=USAGE)

    def extend(*, history, turn, outcomes):
        return [*history, turn.message, ("results", [(o.content, o.is_error) for o in outcomes])]

    return AgentChat(start=lambda q: [("user", q)], stream_turn=stream_turn, extend=extend), seen


def fake_execute(*, call, hits):
    if call.name == "search_documents":
        return ToolResult(content="<documents>…</documents>", summary="找到 1 個片段", hits=[HIT])
    return ToolResult(content="機台不存在", summary="機台不存在", hits=hits, is_error=True)


def test_answers_directly_when_model_calls_no_tool():
    chat, _ = scripted_chat([(["你好"], [])])

    events = list(run_agent(question="嗨", chat=chat, execute=fake_execute))

    assert events == [
        LlmStarted(),
        AnswerDelta("你好"),
        LlmFinished(USAGE),
        AnswerCitations([]),
    ]


def test_runs_tools_then_cites_what_the_search_found():
    chat, seen = scripted_chat([([], [SEARCH]), (["應立即停機 [1]。"], [])])

    events = visible(run_agent(question="主軸異音怎麼辦", chat=chat, execute=fake_execute))

    assert events[0] == AgentToolStep(call=SEARCH, summary="找到 1 個片段", is_error=False)
    assert events[1] == AnswerDelta("應立即停機 [1]。")
    (citation,) = events[2].citations
    assert (citation.number, citation.hit, citation.location) == (1, HIT, "第 2 頁")
    # 第二輪看得到第一輪的工具結果
    assert seen[1][-1] == ("results", [("<documents>…</documents>", False)])


def test_tool_error_is_reported_to_model_and_to_user():
    chat, seen = scripted_chat([(["我來開單。"], [CREATE]), (["開單失敗：機台不存在。"], [])])

    events = list(run_agent(question="幫 CNC-Z99 開單", chat=chat, execute=fake_execute))

    assert AgentToolStep(call=CREATE, summary="機台不存在", is_error=True) in events
    assert seen[1][-1] == ("results", [("機台不存在", True)])
    answer = "".join(e.text for e in events if isinstance(e, AnswerDelta))
    assert answer == "我來開單。\n\n開單失敗：機台不存在。"


def test_stops_when_model_keeps_calling_tools():
    chat, seen = scripted_chat([([], [SEARCH])] * 3)

    with pytest.raises(LlmError, match="3 輪"):
        list(run_agent(question="問題", chat=chat, execute=fake_execute, max_turns=3))

    assert len(seen) == 3
