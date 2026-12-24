"""登入與驗證身分：帳號密碼 → 簽章過的 token → 每次請求換回使用者。"""

import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache, partial
from typing import Any

import jwt
import psycopg

from sop_rag.adapters import entra, users
from sop_rag.config import Settings
from sop_rag.domain.auth import (
    ENTRA_APP_ROLES,
    User,
    hash_password,
    is_correct_password,
    parse_role_map,
)
from sop_rag.domain.entra import (
    PROVIDER,
    REQUIRED_CLAIMS,
    EntraConfig,
    entra_config,
    entra_identity,
    entra_role,
    entra_username,
    is_id_token,
    is_trusted_issuer,
)

ALGORITHM = "HS256"
# 帳號不存在時也拿它算一次雜湊：否則「帳號不存在」回得比「密碼錯」快，可以用回應時間猜出有哪些帳號
DUMMY_HASH = hash_password(password="不存在的帳號", salt=b"\x00" * 16)


class InvalidCredentialsError(Exception):
    """帳號或密碼不對；不區分是哪一個，避免洩漏哪些帳號存在。"""


class InvalidTokenError(Exception):
    """token 沒帶、過期、被改過，或帳號已經不存在。"""


class IdentityProviderUnavailableError(Exception):
    """連不上 Microsoft 取得公鑰；不是 token 的問題，不該讓使用者以為自己登入失敗。"""


# Entra 一律用 RS256 簽 ID token；只收這一種，標頭換成 HS256 或 none 都驗不過
ENTRA_ALGORITHMS = ["RS256"]
# 容忍伺服器與 Microsoft 的時鐘差；太大等於延長過期 token 的壽命
CLOCK_SKEW = timedelta(seconds=60)


@dataclass(frozen=True)
class EntraLogin:
    config: EntraConfig
    role_map: Mapping[str, str]
    # token → 驗簽章用的公鑰；正式環境查 Microsoft 的 JWKS，測試換成本地產生的金鑰
    signing_key_for: Callable[[str], Any]


def build_entra_login(settings: Settings) -> EntraLogin | None:
    """None 代表沒有啟用 Microsoft 登入。"""
    config = entra_config(client_id=settings.entra_client_id, tenant=settings.entra_tenant_id)
    if config is None:
        return None
    return EntraLogin(
        config=config,
        role_map={**ENTRA_APP_ROLES, **parse_role_map(settings.entra_role_map)},
        signing_key_for=partial(entra.signing_key_for_token, jwks_url=config.jwks_url),
    )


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
    # Microsoft 登入建立的帳號沒有密碼，跟帳號不存在一樣處理（也照樣算一次雜湊）
    password_hash = stored.password_hash if stored else None
    is_correct = is_correct_password(password=password, stored=password_hash or DUMMY_HASH)
    if password_hash is None or not is_correct:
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


def verify_entra_id_token(*, token: str, entra_login: EntraLogin) -> dict[str, Any]:
    """驗 Entra 發的 ID token，回傳 claims。任何一項不對都是 InvalidTokenError，不分原因。"""
    config = entra_login.config
    try:
        key = entra_login.signing_key_for(token)
        claims = jwt.decode(
            token,
            key,
            algorithms=ENTRA_ALGORITHMS,
            audience=config.client_id,
            leeway=CLOCK_SKEW,
            # iss 依 token 的 tid 而定（多租用戶），PyJWT 只能比對固定值，
            # 改由 is_trusted_issuer 檢查
            options={"require": list(REQUIRED_CLAIMS), "verify_iss": False},
        )
    except jwt.PyJWKClientConnectionError as error:
        raise IdentityProviderUnavailableError from error
    except jwt.PyJWTError as error:
        raise InvalidTokenError from error
    if not is_trusted_issuer(config=config, claims=claims) or not is_id_token(claims):
        raise InvalidTokenError
    return claims


def login_with_entra(
    *,
    conn: psycopg.Connection,
    id_token: str,
    entra_login: EntraLogin,
    key: str,
    valid_for: timedelta,
) -> tuple[str, User]:
    """Microsoft 的 ID token 換本系統的 token；之後的請求跟帳密登入完全一樣。"""
    claims = verify_entra_id_token(token=id_token, entra_login=entra_login)
    identity = entra_identity(claims)
    user = users.upsert_external(
        conn=conn,
        provider=PROVIDER,
        tenant=identity.tenant,
        subject=identity.object_id,
        username=entra_username(identity),
        display_name=identity.display_name,
        role=entra_role(
            identity=identity, config=entra_login.config, role_map=entra_login.role_map
        ),
    )
    token = issue_token(user=user, key=key, expires_at=datetime.now(UTC) + valid_for)
    return token, user
