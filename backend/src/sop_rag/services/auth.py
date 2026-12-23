"""登入與驗證身分：帳號密碼 → 簽章過的 token → 每次請求換回使用者。"""

import secrets
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import jwt
import psycopg

from sop_rag.adapters import users
from sop_rag.domain.auth import User, hash_password, is_correct_password

ALGORITHM = "HS256"
# 帳號不存在時也拿它算一次雜湊：否則「帳號不存在」回得比「密碼錯」快，可以用回應時間猜出有哪些帳號
DUMMY_HASH = hash_password(password="不存在的帳號", salt=b"\x00" * 16)


class InvalidCredentialsError(Exception):
    """帳號或密碼不對；不區分是哪一個，避免洩漏哪些帳號存在。"""


class InvalidTokenError(Exception):
    """token 沒帶、過期、被改過，或帳號已經不存在。"""


@lru_cache
def _process_key() -> str:
    return secrets.token_hex(32)


def signing_key(configured: str) -> str:
    """簽 token 的金鑰。

    沒設定 AUTH_SECRET 時每次啟動隨機產生一把：公開的 repo 不該有寫死的預設金鑰，
    否則任何人都能自己簽一張管理員的 token。代價是重啟後要重新登入，而且只適用單一行程；
    多個行程或多台機器要設定同一把 AUTH_SECRET。
    """
    return configured or _process_key()


def issue_token(*, user: User, key: str, expires_at: datetime) -> str:
    # 只放帳號：角色每次請求都從資料庫查，調整角色或停用帳號才會立刻生效
    return jwt.encode({"sub": user.username, "exp": expires_at}, key, algorithm=ALGORITHM)


def login(
    *, conn: psycopg.Connection, username: str, password: str, key: str, valid_for: timedelta
) -> tuple[str, User]:
    stored = users.find(conn=conn, username=username)
    is_correct = is_correct_password(
        password=password, stored=stored.password_hash if stored else DUMMY_HASH
    )
    if stored is None or not is_correct:
        raise InvalidCredentialsError
    token = issue_token(user=stored.user, key=key, expires_at=datetime.now(UTC) + valid_for)
    return token, stored.user


def authenticate(*, conn: psycopg.Connection, token: str, key: str) -> User:
    try:
        # 指定演算法：不指定的話，攻擊者可以把標頭改成 none 之類的演算法繞過簽章檢查
        claims = jwt.decode(token, key, algorithms=[ALGORITHM], options={"require": ["sub", "exp"]})
    except jwt.InvalidTokenError as error:
        raise InvalidTokenError from error
    stored = users.find(conn=conn, username=claims["sub"])
    if stored is None:
        raise InvalidTokenError
    return stored.user
