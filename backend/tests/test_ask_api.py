"""/ask 的整合測試：真的資料庫、假的向量化與假的 Claude（不花錢、結果固定）。"""

import json

import pytest
from fastapi.testclient import TestClient

from sop_rag.adapters import db, llm
from sop_rag.adapters.embedding import EMBEDDING_DIMENSIONS
from sop_rag.api.main import (
    app,
    get_agent_chat,
    get_ask_log_saver,
    get_checker,
    get_embedder,
    get_generator,
    get_rewriter,
)
from sop_rag.config import get_settings
from sop_rag.domain.conversation import MAX_HISTORY_ANSWER_CHARS, MAX_HISTORY_TURNS
from sop_rag.domain.prompting import NO_ANSWER
from sop_rag.domain.tools import ModelTurn, TokenUsage, ToolCall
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
def client(admin, headers_for):
    prompts = []
    rewrites = []
    checks = []
    logs = []

    def fake_check(user_message):
        checks.append(user_message)
        yield '{"unsupported": []}'
        yield TokenUsage(input_tokens=120, output_tokens=6)

    def fake_rewrite(user_message):
        rewrites.append(user_message)
        yield "潤滑油多久換一次？"
        yield TokenUsage(input_tokens=80, output_tokens=8)

    def fake_generate(user_message):
        prompts.append(user_message)
        yield "每 500 小時"
        yield "更換潤滑油 [1]。"
        yield TokenUsage(input_tokens=300, output_tokens=15)

    app.dependency_overrides[get_embedder] = lambda: fake_embed
    app.dependency_overrides[get_generator] = lambda: fake_generate
    app.dependency_overrides[get_rewriter] = lambda: fake_rewrite
    app.dependency_overrides[get_checker] = lambda: fake_check
    # 問答紀錄收在清單裡，不寫進開發用的資料庫；真的寫入由 test_ask_logs_api.py 測
    app.dependency_overrides[get_ask_log_saver] = lambda: logs.append
    test_client = TestClient(app, headers=headers_for(admin))
    test_client.post(
        "/documents",
        files={"file": (PREFIX + "保養.md", "# 保養\n\n潤滑油每 500 小時更換".encode())},
    )
    test_client.prompts = prompts
    test_client.rewrites = rewrites
    test_client.checks = checks
    test_client.logs = logs
    yield test_client
    app.dependency_overrides.clear()
    with db.connect(get_settings().database_url) as conn:
        conn.execute("DELETE FROM documents WHERE filename LIKE %s", (PREFIX + "%",))
        conn.execute("DELETE FROM work_orders WHERE description LIKE %s", (PREFIX + "%",))


def data_of(events, name):
    """第一個叫 name 的事件的資料。"""
    return next(data for event, data in events if event == name)


def ask(client, question, *, path="/ask", headers=None, history=None):
    body = {"question": question, **({"history": history} if history is not None else {})}
    response = client.post(path, json=body, headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return parse_sse(response.text)


def test_answer_streams_deltas_then_citations(client):
    events = ask(client, "潤滑油多久換？")

    deltas = [data["text"] for name, data in events if name == "delta"]
    assert "".join(deltas) == "每 500 小時更換潤滑油 [1]。"
    assert [name for name, _ in events][-3:] == ["citations", "faithfulness", "faithfulness"]
    citations = data_of(events, "citations")
    assert citations[0]["number"] == 1
    assert citations[0]["filename"] == PREFIX + "保養.md"
    assert citations[0]["location"] == "保養"
    assert "潤滑油每 500 小時更換" in citations[0]["content"]
    assert "潤滑油多久換？" in client.prompts[0]
    (log,) = client.logs
    assert (log.context.username, log.context.mode, log.context.question) == (
        "admin",
        "ask",
        "潤滑油多久換？",
    )
    assert (log.status, log.llm_calls, log.input_tokens, log.output_tokens) == (
        "answered",
        1,
        300,
        15,
    )


def test_unrelated_question_answers_no_answer_without_calling_llm(client):
    events = ask(client, "無關的問題")

    assert events == [("delta", {"text": NO_ANSWER}), ("citations", [])]
    assert client.prompts == []
    (log,) = client.logs
    assert (log.status, log.llm_calls, log.input_tokens) == ("not_found", 0, 0)


def test_llm_failure_is_sent_as_error_event(client):
    def failing_generate(user_message):
        raise llm.LlmError("Claude API 金鑰無效或未設定（ANTHROPIC_API_KEY）")
        yield  # 讓它成為 generator

    app.dependency_overrides[get_generator] = lambda: failing_generate

    events = ask(client, "潤滑油多久換？")

    assert events == [("error", {"message": "Claude API 金鑰無效或未設定（ANTHROPIC_API_KEY）"})]
    (log,) = client.logs
    assert (log.status, log.error) == ("error", "Claude API 金鑰無效或未設定（ANTHROPIC_API_KEY）")
    assert (log.first_text_ms, log.input_tokens) == (None, None)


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
        "proposal": None,
    }
    assert events[2][1][0]["filename"] == PREFIX + "保養.md"
    (log,) = client.logs
    assert (log.context.mode, log.llm_calls) == ("agent", 2)
    assert [(tool.name, tool.is_error) for tool in log.tools] == [("search_documents", False)]


def scripted_chat(*turns):
    """假的模型：照劇本一輪一輪回「文字、要呼叫的工具」。"""
    script = iter(turns)

    def stream_turn(history):
        texts, calls = next(script)
        yield from texts
        yield ModelTurn(tool_calls=tuple(calls), message=None)

    return AgentChat(
        start=lambda question: [question],
        stream_turn=stream_turn,
        extend=lambda *, history, turn, outcomes: [*history, outcomes],
    )


def test_restricted_document_never_reaches_the_prompt_of_other_roles(client, staff, headers_for):
    client.post(
        "/documents",
        files={"file": (PREFIX + "核決.md", "# 核決\n\n維修費用超過五萬元由廠長核准".encode())},
        data={"allowed_roles": ["engineer"]},
    )
    client.delete(f"/documents/{_document_id(client, PREFIX + '保養.md')}")

    as_staff = ask(client, "維修費用誰核准？", headers=headers_for(staff))
    as_admin = ask(client, "維修費用誰核准？")

    # 一般同仁：沒有任何看得到的切塊，連模型都沒呼叫
    assert as_staff == [("delta", {"text": NO_ANSWER}), ("citations", [])]
    assert len(client.prompts) == 1 and "五萬元" in client.prompts[0]
    assert data_of(as_admin, "citations")[0]["filename"] == PREFIX + "核決.md"


def _document_id(client, filename):
    return next(d["id"] for d in client.get("/documents").json() if d["filename"] == filename)


def test_agent_drafts_a_work_order_and_only_confirmation_creates_it(client, engineer, headers_for):
    headers = headers_for(engineer)
    arguments = {"machine_id": "CNC-A02", "description": PREFIX + "主軸有異音"}
    app.dependency_overrides[get_agent_chat] = lambda: scripted_chat(
        ([], [ToolCall(id="c1", name="create_work_order", arguments=arguments)]),
        (["草稿準備好了，請按確認。"], []),
    )

    events = ask(client, "幫 CNC-A02 開維修單，主軸有異音", path="/agent", headers=headers)

    proposal = events[0][1]["proposal"]
    assert proposal == {**arguments, "priority": "normal"}
    assert events[0][1]["summary"] == "草稿已準備好，等待確認"
    with db.connect(get_settings().database_url) as conn:
        drafted = conn.execute(
            "SELECT count(*) FROM work_orders WHERE description LIKE %s", (PREFIX + "%",)
        ).fetchone()[0]
    assert drafted == 0

    confirmed = client.post("/work-orders", json=proposal, headers=headers)
    duplicate = client.post("/work-orders", json=proposal, headers=headers)

    assert confirmed.status_code == 201
    assert confirmed.json()["order_no"].startswith("WO-")
    assert confirmed.json()["created_by"] == "engineer"
    # 確認時再檢查一次規則：同一台已有未結案的單就不能再開
    assert duplicate.status_code == 409 and "已有未結案的維修單" in duplicate.json()["detail"]


def test_work_order_endpoint_checks_permission_and_arguments(client, staff, headers_for):
    order = {"machine_id": "CNC-A02", "description": PREFIX + "主軸有異音"}

    forbidden = client.post("/work-orders", json=order, headers=headers_for(staff))
    invalid = client.post("/work-orders", json={**order, "machine_id": "一號機"})
    unknown = client.post("/work-orders", json={**order, "machine_id": "CNC-Z99"})

    assert forbidden.status_code == 403 and "沒有開維修單的權限" in forbidden.json()["detail"]
    assert invalid.status_code == 422
    assert unknown.status_code == 409 and "機台主檔沒有 CNC-Z99" in unknown.json()["detail"]


HISTORY = [{"question": "CNC-A01 要保養什麼？", "answer": "要更換潤滑油 [1]。"}]


def test_single_question_does_not_call_the_rewriter(client):
    events = ask(client, "潤滑油多久換？")

    assert "rewritten" not in [name for name, _ in events]
    assert client.rewrites == []
    assert client.logs[0].rewritten_question is None


def test_follow_up_is_rewritten_and_retrieval_uses_the_rewritten_question(client):
    # 追問帶「無關」：原句拿去檢索會被門檻擋下，改寫後的問題才找得到切塊
    events = ask(client, "那無關的那個呢？", history=HISTORY)

    assert events[0] == ("rewritten", {"question": "潤滑油多久換一次？"})
    assert data_of(events, "citations")[0]["filename"] == PREFIX + "保養.md"
    assert "CNC-A01 要保養什麼？" in client.rewrites[0]
    assert "<question>那無關的那個呢？</question>" in client.rewrites[0]
    # 回答時也附上歷史，問題用改寫後的版本、原話附在後面
    assert "<history>" in client.prompts[0]
    assert "問題：潤滑油多久換一次？（使用者原本的說法：那無關的那個呢？）" in client.prompts[0]
    (log,) = client.logs
    assert log.context.question == "那無關的那個呢？"
    assert log.rewritten_question == "潤滑油多久換一次？"
    # 改寫也算一次 LLM 呼叫，token 一起加總
    assert (log.llm_calls, log.input_tokens, log.output_tokens) == (2, 380, 23)


def test_rewrite_failure_falls_back_to_the_original_follow_up(client):
    def failing_rewrite(user_message):
        raise llm.LlmError("Ollama 的回答超過長度上限被截斷，請把問題問得具體一點再試")
        yield

    app.dependency_overrides[get_rewriter] = lambda: failing_rewrite

    events = ask(client, "那它多久換一次？", history=HISTORY)

    # 改寫失敗不讓整題失敗：用原句檢索、照常回答，畫面上看得到用的是原句
    assert events[0] == ("rewritten", {"question": "那它多久換一次？"})
    assert data_of(events, "citations")[0]["number"] == 1
    (log,) = client.logs
    assert (log.status, log.error, log.rewritten_question) == ("answered", None, "那它多久換一次？")
    # 改寫那次呼叫沒拿到用量，整題的 token 照規則記 NULL
    assert (log.llm_calls, log.input_tokens) == (2, None)


def test_history_longer_than_the_limit_is_rejected(client):
    history = HISTORY * (MAX_HISTORY_TURNS + 1)

    response = client.post("/ask", json={"question": "那 B 呢？", "history": history})

    assert response.status_code == 422


def test_agent_gets_the_history_in_its_first_message(client):
    started = []
    chat = scripted_chat((["好的。"], []))
    app.dependency_overrides[get_agent_chat] = lambda: AgentChat(
        start=lambda question: started.append(question) or [question],
        stream_turn=chat.stream_turn,
        extend=chat.extend,
    )

    events = ask(client, "那它多久換一次？", path="/agent", history=HISTORY)

    assert [name for name, _ in events] == ["delta", "citations"]
    assert started[0].startswith("<history>")
    assert "CNC-A01 要保養什麼？" in started[0] and started[0].endswith("問題：那它多久換一次？")
    assert client.rewrites == []


def test_answer_is_checked_sentence_by_sentence_after_citations(client):
    events = ask(client, "潤滑油多久換？")

    assert events[-2:] == [
        ("faithfulness", {"status": "checking"}),
        ("faithfulness", {"status": "checked", "sentences": 1, "unsupported": []}),
    ]
    (message,) = client.checks
    assert '<sentence id="1" cites="1">每 500 小時更換潤滑油 [1]。</sentence>' in message
    assert "潤滑油每 500 小時更換" in message
    (log,) = client.logs
    assert vars(log.faithfulness) == {
        "status": "checked",
        "sentences": 1,
        "unsupported": 0,
        "ms": log.faithfulness.ms,
        "input_tokens": 120,
        "output_tokens": 6,
        "error": None,
    }
    # 回答本身的用量不含檢查，檢查另外記
    assert (log.llm_calls, log.input_tokens, log.output_tokens) == (1, 300, 15)


def test_unsupported_sentences_are_sent_with_their_text(client):
    def flagging_check(user_message):
        yield '```json\n{"unsupported": [1]}\n```'
        yield TokenUsage(input_tokens=120, output_tokens=9)

    app.dependency_overrides[get_checker] = lambda: flagging_check

    events = ask(client, "潤滑油多久換？")

    assert events[-1] == (
        "faithfulness",
        {
            "status": "checked",
            "sentences": 1,
            "unsupported": [
                {"text": "每 500 小時更換潤滑油 [1]。", "cited": [1], "start": 0, "end": 18}
            ],
        },
    )
    assert client.logs[0].faithfulness.unsupported == 1


@pytest.mark.parametrize(
    ("verdict", "message"),
    [
        (
            llm.LlmError("Gemini API 暫時無法使用（HTTP 503）"),
            "Gemini API 暫時無法使用（HTTP 503）",
        ),
        ("全部都有依據", "忠實度檢查的結果不是 JSON"),
    ],
)
def test_check_failure_keeps_the_answer_and_reports_unchecked(client, verdict, message):
    def failing_check(user_message):
        if isinstance(verdict, Exception):
            raise verdict
        yield verdict

    app.dependency_overrides[get_checker] = lambda: failing_check

    events = ask(client, "潤滑油多久換？")

    assert "".join(d["text"] for n, d in events if n == "delta") == "每 500 小時更換潤滑油 [1]。"
    assert data_of(events, "citations")[0]["number"] == 1
    assert events[-1] == ("faithfulness", {"status": "failed", "message": message})
    (log,) = client.logs
    # 回答已經送出：這一題仍算已回答，只是檢查失敗
    assert (log.status, log.error) == ("answered", None)
    assert (log.faithfulness.status, log.faithfulness.error) == ("failed", message)


def test_refusal_is_not_checked(client):
    def refusing_generate(user_message):
        yield NO_ANSWER
        yield TokenUsage(input_tokens=300, output_tokens=5)

    app.dependency_overrides[get_generator] = lambda: refusing_generate

    events = ask(client, "潤滑油多久換？")

    assert "faithfulness" not in [name for name, _ in events]
    assert client.checks == []
    assert client.logs[0].faithfulness is None


def test_history_answer_longer_than_the_limit_is_rejected(client):
    history = [{"question": "前一題", "answer": "字" * (MAX_HISTORY_ANSWER_CHARS + 1)}]

    response = client.post("/ask", json={"question": "那 B 呢？", "history": history})

    assert response.status_code == 422
    assert client.rewrites == []


@pytest.mark.parametrize(
    "output",
    [
        "",
        # 模型直接回答了，不是改寫：帶引用編號、或寫了好幾句
        "潤滑油每 500 小時更換 [1]。",
        "潤滑油每 500 小時更換。油位低於下限要補充。",
    ],
)
def test_unusable_rewrite_falls_back_to_the_original_follow_up(client, output):
    def answering_rewrite(user_message):
        yield output
        yield TokenUsage(input_tokens=80, output_tokens=8)

    app.dependency_overrides[get_rewriter] = lambda: answering_rewrite

    events = ask(client, "那它多久換一次？", history=HISTORY)

    # 退回原句也照樣告訴前端：畫面上看得到實際拿去檢索的是原句
    assert events[0] == ("rewritten", {"question": "那它多久換一次？"})
    assert "問題：那它多久換一次？" in client.prompts[0]
    assert "使用者原本的說法" not in client.prompts[0]
    assert client.logs[0].rewritten_question == "那它多久換一次？"
