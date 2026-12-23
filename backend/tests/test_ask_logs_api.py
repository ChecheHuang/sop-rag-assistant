"""使用紀錄的整合測試：真的寫進資料庫再從 API 讀回來，並檢查只有管理員看得到。"""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from sop_rag.adapters import db
from sop_rag.api.main import app, get_embedder, get_generator
from sop_rag.config import get_settings
from sop_rag.domain.ask_log import AskContext, AskLog, FaithfulnessLog, ToolUse
from sop_rag.services.ask_logging import build_ask_log_saver

pytestmark = pytest.mark.db

PREFIX = "pytest-"
ENDPOINTS = ["/ask-logs", "/ask-logs/summary"]
LOG = AskLog(
    context=AskContext(
        asked_at=datetime.now(UTC),
        username="engineer",
        role="engineer",
        mode="agent",
        provider="gemini",
        model="g-test",
        question=PREFIX + "上週哪一台良率最低？",
    ),
    status="error",
    error="連不上",
    total_ms=1234,
    first_text_ms=None,
    llm_calls=2,
    tools=(
        ToolUse(name="get_yield_report", is_error=True),
        ToolUse(name="search_documents", is_error=False),
    ),
    input_tokens=None,
    output_tokens=None,
    rewritten_question="上週哪一台 AOI 的實際良率最低？",
    faithfulness=FaithfulnessLog(
        status="checked",
        sentences=4,
        unsupported=1,
        ms=850,
        input_tokens=410,
        output_tokens=12,
        error=None,
    ),
)


@pytest.fixture
def client(admin, headers_for):
    yield TestClient(app, headers=headers_for(admin))
    app.dependency_overrides.clear()
    with db.connect(get_settings().database_url) as conn:
        conn.execute("DELETE FROM ask_logs WHERE question LIKE %s", (PREFIX + "%",))


def save(log):
    build_ask_log_saver(get_settings().database_url)(log)


def test_saved_log_can_be_read_back_newest_first(client):
    save(LOG)
    save(LOG)

    page = client.get("/ask-logs", params={"page_size": 1}).json()

    assert page["total"] >= 2
    (item,) = page["items"]
    assert datetime.fromisoformat(item.pop("asked_at")) == LOG.context.asked_at
    assert item == {
        "username": "engineer",
        "role_label": "設備工程師",
        "mode": "agent",
        "provider": "gemini",
        "model": "g-test",
        "question": PREFIX + "上週哪一台良率最低？",
        "status": "error",
        "error": "連不上",
        "total_ms": 1234,
        "first_text_ms": None,
        "llm_calls": 2,
        "tools": [
            {"name": "get_yield_report", "is_error": True},
            {"name": "search_documents", "is_error": False},
        ],
        "input_tokens": None,
        "output_tokens": None,
        "rewritten_question": "上週哪一台 AOI 的實際良率最低？",
        "faithfulness": {
            "status": "checked",
            "sentences": 4,
            "unsupported": 1,
            "ms": 850,
            "input_tokens": 410,
            "output_tokens": 12,
            "error": None,
        },
    }


def test_summary_includes_new_logs(client):
    before = client.get("/ask-logs/summary", params={"days": 1}).json()
    save(LOG)
    after = client.get("/ask-logs/summary", params={"days": 1}).json()

    assert (after["total"] - before["total"], after["errors"] - before["errors"]) == (1, 1)
    assert "get_yield_report" in {tool["name"] for tool in after["tools"]}


def test_asking_writes_a_log_even_when_it_crashes(client, admin, headers_for):
    def broken_embed(texts):
        raise RuntimeError("向量化壞了")

    app.dependency_overrides[get_embedder] = lambda: broken_embed
    app.dependency_overrides[get_generator] = lambda: None

    # 不是 LLM 的錯誤也要留下紀錄。照真的伺服器那樣只斷線，不把例外丟回測試
    TestClient(app, headers=headers_for(admin), raise_server_exceptions=False).post(
        "/ask", json={"question": PREFIX + "潤滑油多久換？"}
    )

    (item, *_) = client.get("/ask-logs").json()["items"]
    assert (item["question"], item["status"], item["error"]) == (
        PREFIX + "潤滑油多久換？",
        "error",
        "RuntimeError：向量化壞了",
    )


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_only_admins_may_read_usage(client, staff, engineer, headers_for, endpoint):
    refused = [client.get(endpoint, headers=headers_for(user)) for user in (staff, engineer)]

    assert [response.status_code for response in refused] == [403, 403]
    assert "沒有查看使用紀錄的權限" in refused[0].json()["detail"]
    assert client.get(endpoint).status_code == 200
    assert TestClient(app).get(endpoint).status_code == 401


@pytest.mark.parametrize(
    ("endpoint", "params"),
    [
        ("/ask-logs", {"page": 0}),
        ("/ask-logs", {"page_size": 101}),
        ("/ask-logs/summary", {"days": 91}),
    ],
)
def test_out_of_range_parameters_are_rejected(client, endpoint, params):
    assert client.get(endpoint, params=params).status_code == 422
