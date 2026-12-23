"""/ask 的整合測試：真的資料庫、假的向量化與假的 Claude（不花錢、結果固定）。"""

import json

import pytest
from fastapi.testclient import TestClient

from sop_rag.adapters import db, llm
from sop_rag.adapters.embedding import EMBEDDING_DIMENSIONS
from sop_rag.api.main import app, get_agent_chat, get_embedder, get_generator
from sop_rag.config import get_settings
from sop_rag.domain.prompting import NO_ANSWER
from sop_rag.domain.tools import ModelTurn, ToolCall
from sop_rag.services.agent import AgentChat

pytestmark = pytest.mark.db

PREFIX = "pytest-"
# 假向量：文件與「相關問題」同方向（相似度 1），「無關問題」垂直（相似度 0）
RELATED = [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)
UNRELATED = [0.0, 1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 2)


def fake_embed(texts):
    return [UNRELATED if "無關" in text else RELATED for text in texts]


def parse_sse(body: str) -> list[tuple[str, object]]:
    events = []
    for block in body.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((fields["event"], json.loads(fields["data"])))
    return events


@pytest.fixture
def client():
    prompts = []

    def fake_generate(user_message):
        prompts.append(user_message)
        yield "每 500 小時"
        yield "更換潤滑油 [1]。"

    app.dependency_overrides[get_embedder] = lambda: fake_embed
    app.dependency_overrides[get_generator] = lambda: fake_generate
    test_client = TestClient(app)
    test_client.post(
        "/documents",
        files={"file": (PREFIX + "保養.md", "# 保養\n\n潤滑油每 500 小時更換".encode())},
    )
    test_client.prompts = prompts
    yield test_client
    app.dependency_overrides.clear()
    with db.connect(get_settings().database_url) as conn:
        conn.execute("DELETE FROM documents WHERE filename LIKE %s", (PREFIX + "%",))


def ask(client, question, *, path="/ask"):
    response = client.post(path, json={"question": question})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return parse_sse(response.text)


def test_answer_streams_deltas_then_citations(client):
    events = ask(client, "潤滑油多久換？")

    deltas = [data["text"] for name, data in events if name == "delta"]
    assert "".join(deltas) == "每 500 小時更換潤滑油 [1]。"
    name, citations = events[-1]
    assert name == "citations"
    assert citations[0]["number"] == 1
    assert citations[0]["filename"] == PREFIX + "保養.md"
    assert citations[0]["location"] == "保養"
    assert "潤滑油每 500 小時更換" in citations[0]["content"]
    assert "潤滑油多久換？" in client.prompts[0]


def test_unrelated_question_answers_no_answer_without_calling_llm(client):
    events = ask(client, "無關的問題")

    assert events == [("delta", {"text": NO_ANSWER}), ("citations", [])]
    assert client.prompts == []


def test_llm_failure_is_sent_as_error_event(client):
    def failing_generate(user_message):
        raise llm.LlmError("Claude API 金鑰無效或未設定（ANTHROPIC_API_KEY）")
        yield  # 讓它成為 generator

    app.dependency_overrides[get_generator] = lambda: failing_generate

    events = ask(client, "潤滑油多久換？")

    assert events == [("error", {"message": "Claude API 金鑰無效或未設定（ANTHROPIC_API_KEY）"})]


@pytest.mark.parametrize("question", ["", "   ", "字" * 1001])
def test_invalid_question_is_rejected(client, question):
    assert client.post("/ask", json={"question": question}).status_code == 422


def test_agent_streams_tool_steps_between_text_and_ends_with_citations(client):
    search = ToolCall(id="c1", name="search_documents", arguments={"query": "潤滑油多久換"})
    turns = iter([([], [search]), (["每 500 小時更換 [1]。"], [])])

    def stream_turn(history):
        texts, calls = next(turns)
        yield from texts
        yield ModelTurn(tool_calls=tuple(calls), message=None)

    app.dependency_overrides[get_agent_chat] = lambda: AgentChat(
        start=lambda question: [question],
        stream_turn=stream_turn,
        extend=lambda *, history, turn, outcomes: [*history, outcomes],
    )

    events = ask(client, "潤滑油多久換？", path="/agent")

    assert [name for name, _ in events] == ["tool", "delta", "citations"]
    assert events[0][1] == {
        "name": "search_documents",
        "arguments": {"query": "潤滑油多久換"},
        "summary": "找到 1 個片段",
        "is_error": False,
    }
    assert events[2][1][0]["filename"] == PREFIX + "保養.md"
