"""各測試共用的示範帳號與登入標頭。帳號對應 db/init.sql 的三個示範使用者。"""

from datetime import UTC, datetime, timedelta

import pytest

from sop_rag.config import get_settings
from sop_rag.domain.auth import ADMIN, ENGINEER, STAFF, User
from sop_rag.services import auth


@pytest.fixture
def staff() -> User:
    return User(username="staff", display_name="王小明", role=STAFF)


@pytest.fixture
def engineer() -> User:
    return User(username="engineer", display_name="李志豪", role=ENGINEER)


@pytest.fixture
def admin() -> User:
    return User(username="admin", display_name="陳怡君", role=ADMIN)


@pytest.fixture
def headers_for():
    """回傳「使用者 → 帶著有效 token 的請求標頭」。"""

    def headers(user: User) -> dict[str, str]:
        token = auth.issue_token(
            user=user,
            key=auth.signing_key(get_settings().auth_secret),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        return {"Authorization": f"Bearer {token}"}

    return headers
