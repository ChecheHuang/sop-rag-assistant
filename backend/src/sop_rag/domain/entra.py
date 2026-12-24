"""Microsoft Entra ID 單一登入的規則：設定、ID token 的 claims 怎麼判斷、對應到哪個帳號與角色。

全部是純函式；抓金鑰、驗簽章在 services/auth.py 與 adapters/entra.py。
"""

import hashlib
import hmac
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sop_rag.domain.auth import GUID, STAFF, external_role

LOGIN_HOST = "https://login.microsoftonline.com"
# 多租用戶只支援 organizations（公司或學校帳號），而且要列出允許的租用戶。
# 不支援 common／consumers：個人 Microsoft 帳號誰都能申請，等於對外公開
MULTI_TENANT = "organizations"
# 個人 Microsoft 帳號（outlook.com 等）共用的租用戶 ID；任何設定下都不收
PERSONAL_ACCOUNTS_TENANT = "9188040d-6c67-4c5b-b112-36a304b66dad"
PROVIDER = "entra"
# 驗完簽章後一定要有的 claims；oid、tid 是對應帳號用的，nonce 用來防重放（見 services/auth.py）
REQUIRED_CLAIMS = ("iss", "aud", "exp", "nbf", "iat", "sub", "oid", "tid", "ver", "nonce")
# 只有 access token 才有的 claims：scp（委派權限）、azp（v2 的呼叫端應用程式）、appid（v1）、
# idtyp（access token 的選用 claim，app／user）。有任何一個就不是 ID token
ACCESS_TOKEN_CLAIMS = ("scp", "azp", "appid", "idtyp")
# 顯示名稱會進到助理的系統提示；多租用戶時是別家公司的使用者自己填的，要限制長度與字元
MAX_DISPLAY_NAME = 50
DISPLAY_NAME_FORBIDDEN = re.compile(r"[<>{}\[\]`]")


class InvalidEntraConfigError(ValueError):
    """ENTRA_CLIENT_ID／ENTRA_TENANT_ID／ENTRA_ALLOWED_TENANTS 的值不對。"""


@dataclass(frozen=True)
class EntraConfig:
    """已經驗證過的 Entra 設定；建立時就檢查，之後用到的地方不必再驗。"""

    client_id: str
    tenant: str
    # 多租用戶時允許登入的租用戶；單一租用戶時是空的（只收 tenant 本身）
    allowed_tenants: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not GUID.match(self.client_id):
            raise InvalidEntraConfigError("ENTRA_CLIENT_ID 要填應用程式（用戶端）識別碼，是 GUID")
        # 不收網域名稱（contoso.onmicrosoft.com）：token 的 iss 寫的是租用戶 GUID，
        # 填網域就比對不起來
        if self.tenant != MULTI_TENANT and not GUID.match(self.tenant):
            raise InvalidEntraConfigError(
                "ENTRA_TENANT_ID 要填目錄（租用戶）識別碼（GUID），或 organizations"
            )
        if PERSONAL_ACCOUNTS_TENANT in {self.tenant, *self.allowed_tenants}:
            raise InvalidEntraConfigError("不支援個人 Microsoft 帳號的租用戶")
        if self.is_multi_tenant and not self.allowed_tenants:
            # 預設拒絕：organizations 不設允許清單＝任何人自建一個租用戶就能登入
            raise InvalidEntraConfigError(
                "ENTRA_TENANT_ID=organizations 時要在 ENTRA_ALLOWED_TENANTS 列出允許的租用戶 ID"
            )
        if not self.is_multi_tenant and self.allowed_tenants:
            raise InvalidEntraConfigError(
                "ENTRA_ALLOWED_TENANTS 只用在 ENTRA_TENANT_ID=organizations；單一租用戶不必設"
            )
        bad = sorted(tenant for tenant in self.allowed_tenants if not GUID.match(tenant))
        if bad:
            raise InvalidEntraConfigError(f"ENTRA_ALLOWED_TENANTS 要是 GUID：{'、'.join(bad)}")

    @property
    def is_multi_tenant(self) -> bool:
        return self.tenant == MULTI_TENANT

    @property
    def authority(self) -> str:
        return f"{LOGIN_HOST}/{self.tenant}"

    @property
    def jwks_url(self) -> str:
        return f"{LOGIN_HOST}/{self.tenant}/discovery/v2.0/keys"


def entra_config(*, client_id: str, tenant: str, allowed_tenants: str = "") -> EntraConfig | None:
    """None 代表沒有啟用 Microsoft 登入；只填一半視為設定錯誤，不默默停用。"""
    client_id, tenant = client_id.strip().lower(), tenant.strip().lower()
    allowed = frozenset(t.strip().lower() for t in allowed_tenants.split(",") if t.strip())
    if not client_id and not tenant and not allowed:
        return None
    if not client_id or not tenant:
        raise InvalidEntraConfigError("ENTRA_CLIENT_ID 與 ENTRA_TENANT_ID 要一起設定")
    return EntraConfig(client_id=client_id, tenant=tenant, allowed_tenants=allowed)


@dataclass(frozen=True)
class EntraIdentity:
    tenant: str
    # oid：使用者在該租用戶裡不變的物件 ID。不用 email／preferred_username 當身分或授權：
    # 那兩個可以改、可以被回收給別人
    object_id: str
    display_name: str
    app_roles: tuple[str, ...]


def is_trusted_issuer(*, config: EntraConfig, claims: Mapping[str, Any]) -> bool:
    """iss 要是「這個 token 所屬的租用戶」發的 v2.0 端點，而且是允許的租用戶。

    多租用戶時 Microsoft 公布的 issuer 是範本 .../{tenantid}/v2.0，
    要用 token 自己的 tid 代入再比對；tid 還要在允許清單裡。
    單一租用戶時 tid 要等於設定的那一個，其他公司的帳號即使簽章正確也不收。
    """
    tenant = claims.get("tid")
    if not isinstance(tenant, str) or not GUID.match(tenant):
        return False
    if tenant == PERSONAL_ACCOUNTS_TENANT:
        return False
    allowed = config.allowed_tenants if config.is_multi_tenant else {config.tenant}
    if tenant not in allowed:
        return False
    return claims.get("iss") == f"{LOGIN_HOST}/{tenant}/v2.0"


def is_id_token(claims: Mapping[str, Any]) -> bool:
    """v2.0 的 ID token：帶著我們發的 nonce、oid 是 GUID，沒有任何 access token 才有的 claim。"""
    return (
        claims.get("ver") == "2.0"
        and isinstance(claims.get("nonce"), str)
        and isinstance(claims.get("oid"), str)
        and bool(GUID.match(claims["oid"]))
        and not any(name in claims for name in ACCESS_TOKEN_CLAIMS)
    )


def clean_display_name(name: object) -> str | None:
    """去掉控制字元、角括號這類可以拿來在提示裡假裝成指令或標籤的字元，並限制長度。"""
    if not isinstance(name, str):
        return None
    visible = "".join(
        " " if unicodedata.category(char).startswith(("C", "Z")) else char for char in name
    )
    cleaned = " ".join(DISPLAY_NAME_FORBIDDEN.sub("", visible).split())[:MAX_DISPLAY_NAME]
    return cleaned or None


def entra_identity(claims: Mapping[str, Any]) -> EntraIdentity:
    roles = claims.get("roles")
    return EntraIdentity(
        tenant=claims["tid"],
        object_id=claims["oid"],
        # preferred_username 只拿來顯示，不做身分或授權
        display_name=clean_display_name(claims.get("name"))
        or clean_display_name(claims.get("preferred_username"))
        or "Microsoft 使用者",
        app_roles=_app_roles(roles),
    )


def _app_roles(roles: object) -> tuple[str, ...]:
    if not isinstance(roles, Sequence) or isinstance(roles, str):
        return ()
    return tuple(role for role in roles if isinstance(role, str))


def entra_username(identity: EntraIdentity) -> str:
    """本系統的帳號名稱。由 oid 產生：不會跟示範帳號撞名，email 改了也還是同一個人。"""
    return f"entra-{identity.object_id}"


def entra_role(*, identity: EntraIdentity, config: EntraConfig, role_map: Mapping[str, str]) -> str:
    """多租用戶時一律是一般同仁。

    App Role 是在「使用者所屬的租用戶」裡指派的；允許清單裡的別家公司，管理員也能在他們那邊
    把 SOP.Admin 指派給自己的人。只有自己的租用戶給的角色才能信。
    """
    if config.is_multi_tenant:
        return STAFF
    return external_role(
        app_roles=identity.app_roles, object_id=identity.object_id, role_map=role_map
    )


# ---- nonce：後端發、Entra 原樣放進 ID token、後端收回時比對，防止截到的 ID token 被重放 ----


def sign_nonce(*, key: bytes, random_part: str, expires_at: int) -> str:
    """「亂數.到期時間（Unix 秒）.HMAC」。簽過才不用把發出的 nonce 都存起來，只要記用過的。"""
    body = f"{random_part}.{expires_at}"
    return f"{body}.{_nonce_mac(key=key, body=body)}"


def nonce_expiry(*, nonce: str, key: bytes, now: int) -> int | None:
    """簽章正確且還沒過期時回傳到期時間；否則 None。"""
    random_part, _, rest = nonce.partition(".")
    expires, _, mac = rest.partition(".")
    if not random_part or not expires.isdigit() or not mac:
        return None
    body = f"{random_part}.{expires}"
    if not hmac.compare_digest(mac, _nonce_mac(key=key, body=body)):
        return None
    return int(expires) if int(expires) > now else None


def _nonce_mac(*, key: bytes, body: str) -> str:
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
