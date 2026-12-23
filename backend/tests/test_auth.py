from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from sop_rag.adapters import db
from sop_rag.api.main import app
from sop_rag.config import get_settings
from sop_rag.domain.auth import (
    ADMIN,
    CREATE_WORK_ORDERS,
    ENGINEER,
    MANAGE_DOCUMENTS,
    STAFF,
    VIEW_USAGE,
    InvalidAudienceError,
    can,
    document_audience,
    hash_password,
    is_correct_password,
    roles_with,
)
from sop_rag.domain.prompting import agent_system_prompt
from sop_rag.domain.tools import AOI_TOOL_SPECS, CREATE_WORK_ORDER, TOOL_SPECS, tools_for
from sop_rag.services import auth

TODAY = date(2026, 12, 16)
KEY = "測試用金鑰-" + "k" * 32


def test_permissions_follow_the_role_table(staff, engineer, admin):
    assert [can(user, CREATE_WORK_ORDERS) for user in (staff, engineer, admin)] == [
        False,
        True,
        True,
    ]
    assert [can(user, MANAGE_DOCUMENTS) for user in (staff, engineer, admin)] == [
        False,
        False,
        True,
    ]
    assert roles_with(CREATE_WORK_ORDERS) == [ENGINEER, ADMIN]
    assert roles_with(VIEW_USAGE) == [ADMIN]


def test_document_audience_always_includes_admin_and_none_means_everyone():
    assert document_audience(None) is None
    assert document_audience([]) is None
    assert document_audience([ENGINEER]) == (ENGINEER, ADMIN)
    assert document_audience([ADMIN, STAFF, STAFF]) == (STAFF, ADMIN)


def test_document_audience_rejects_unknown_role():
    with pytest.raises(InvalidAudienceError, match="boss"):
        document_audience(["boss"])


def test_password_hash_verifies_only_the_right_password():
    stored = hash_password(password="demo-engineer", salt=b"s" * 16)

    assert is_correct_password(password="demo-engineer", stored=stored)
    assert not is_correct_password(password="demo-Engineer", stored=stored)
    assert not is_correct_password(password="demo-engineer", stored="不是雜湊")
    assert "demo-engineer" not in stored


def test_tool_is_not_offered_without_permission(staff, engineer):
    assert CREATE_WORK_ORDER not in {spec.name for spec in tools_for(user=staff, specs=TOOL_SPECS)}
    assert CREATE_WORK_ORDER in {spec.name for spec in tools_for(user=engineer, specs=TOOL_SPECS)}


def test_agent_prompt_tells_who_the_user_is_and_what_they_may_do(staff, engineer):
    staff_prompt = agent_system_prompt(user=staff, tools=TOOL_SPECS, today=TODAY)
    engineer_prompt = agent_system_prompt(user=engineer, tools=TOOL_SPECS, today=TODAY)

    assert "王小明（一般同仁）" in staff_prompt
    assert "沒有開維修單的權限" in staff_prompt and "設備工程師" in staff_prompt
    assert "按下確認後才會成立" in engineer_prompt
    assert "沒有開維修單的權限" not in engineer_prompt


def test_agent_prompt_mentions_reports_and_dates_only_when_aoi_is_connected(staff):
    specs = (*TOOL_SPECS, *AOI_TOOL_SPECS)
    connected = agent_system_prompt(
        user=staff, tools=tools_for(user=staff, specs=specs), today=TODAY
    )
    not_connected = agent_system_prompt(user=staff, tools=TOOL_SPECS, today=TODAY)

    assert "get_yield_report" in connected and "上週是 2026-12-07 到 2026-12-13" in connected
    assert "AOI" not in not_connected and "2026" not in not_connected


@pytest.fixture
def conn():
    with db.connect(get_settings().database_url) as connection:
        yield connection


@pytest.mark.db
def test_login_returns_token_that_authenticates_as_that_user(conn, engineer):
    token, user = auth.login(
        conn=conn,
        username="engineer",
        password="demo-engineer",
        key=KEY,
        valid_for=timedelta(minutes=5),
    )

    assert user == engineer
    assert auth.authenticate(conn=conn, token=token, key=KEY) == engineer


@pytest.mark.db
@pytest.mark.parametrize(
    ("username", "password"), [("engineer", "demo-staff"), ("nobody", "demo-engineer")]
)
def test_login_rejects_wrong_password_and_unknown_user_the_same_way(conn, username, password):
    with pytest.raises(auth.InvalidCredentialsError):
        auth.login(
            conn=conn,
            username=username,
            password=password,
            key=KEY,
            valid_for=timedelta(minutes=5),
        )


@pytest.mark.db
def test_expired_tampered_or_orphan_tokens_are_rejected(conn, engineer):
    now = datetime.now(UTC)
    expired = auth.issue_token(user=engineer, key=KEY, expires_at=now - timedelta(seconds=1))
    other_key = auth.issue_token(user=engineer, key="x" * 40, expires_at=now + timedelta(hours=1))
    removed_user = auth.issue_token(
        user=type(engineer)(username="已離職", display_name="", role=ENGINEER),
        key=KEY,
        expires_at=now + timedelta(hours=1),
    )

    for token in (expired, other_key, removed_user, "不是 token"):
        with pytest.raises(auth.InvalidTokenError):
            auth.authenticate(conn=conn, token=token, key=KEY)


@pytest.mark.db
def test_role_comes_from_database_not_from_token(conn, engineer):
    # token 裡自稱的角色不算數：只認帳號，角色每次都查資料庫
    forged = auth.issue_token(
        user=type(engineer)(username="staff", display_name="", role=ADMIN),
        key=KEY,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )

    assert auth.authenticate(conn=conn, token=forged, key=KEY).role == STAFF


@pytest.mark.db
def test_login_api_and_me():
    client = TestClient(app)

    wrong = client.post("/auth/login", json={"username": "admin", "password": "猜的"})
    ok = client.post("/auth/login", json={"username": "admin", "password": "demo-admin"})

    assert (wrong.status_code, wrong.json()["detail"]) == (401, "帳號或密碼不正確")
    assert ok.status_code == 200
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {ok.json()['token']}"})
    assert me.json() == {
        "username": "admin",
        "display_name": "陳怡君",
        "role": "admin",
        "role_label": "文件管理員",
        "permissions": ["create_work_orders", "manage_documents", "view_usage"],
    }


@pytest.mark.db
@pytest.mark.parametrize(
    ("method", "path"),
    [("get", "/documents"), ("get", "/auth/me"), ("post", "/ask"), ("post", "/agent")],
)
def test_endpoints_require_login(method, path):
    response = getattr(TestClient(app), method)(path)

    assert (response.status_code, response.json()["detail"]) == (401, "請先登入")
