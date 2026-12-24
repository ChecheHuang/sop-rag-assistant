"""Microsoft Entra ID 單一登入的規則：設定、ID token 的 claims 怎麼判斷、對應到哪個帳號與角色。

全部是純函式；抓金鑰、驗簽章在 services/auth.py 與 adapters/entra.py。
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sop_rag.domain.auth import STAFF, external_role

LOGIN_HOST = "https://login.microsoftonline.com"
# 多租用戶：organizations 只收公司或學校帳號；common 再加上個人 Microsoft 帳號
MULTI_TENANT = frozenset({"organizations", "common"})
PROVIDER = "entra"
# 驗完簽章後一定要有的 claims；oid、tid 是對應帳號用的，少了就無法判斷是誰
REQUIRED_CLAIMS = ("iss", "aud", "exp", "nbf", "iat", "sub", "oid", "tid", "ver")
# 只有 access token 才有的 claims：scp（委派權限）、azp（v2 的呼叫端應用程式）、appid（v1）。
# 前端拿錯成 access token（例如呼叫 Graph 用的），或有人拿別的 access token 來換，都在這裡擋掉
ACCESS_TOKEN_CLAIMS = ("scp", "azp", "appid")
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class InvalidEntraConfigError(ValueError):
    """ENTRA_CLIENT_ID／ENTRA_TENANT_ID 的值不對。"""


@dataclass(frozen=True)
class EntraConfig:
    """已經驗證過的 Entra 設定；建立時就檢查，之後用到的地方不必再驗。"""

    client_id: str
    tenant: str

    def __post_init__(self) -> None:
        if not GUID.match(self.client_id):
            raise InvalidEntraConfigError("ENTRA_CLIENT_ID 要填應用程式（用戶端）識別碼，是 GUID")
        # 不收網域名稱（contoso.onmicrosoft.com）：token 的 iss 寫的是租用戶 GUID，
        # 填網域就比對不起來
        if self.tenant not in MULTI_TENANT and not GUID.match(self.tenant):
            raise InvalidEntraConfigError(
                "ENTRA_TENANT_ID 要填目錄（租用戶）識別碼（GUID），或 organizations／common"
            )

    @property
    def is_multi_tenant(self) -> bool:
        return self.tenant in MULTI_TENANT

    @property
    def authority(self) -> str:
        return f"{LOGIN_HOST}/{self.tenant}"

    @property
    def jwks_url(self) -> str:
        return f"{LOGIN_HOST}/{self.tenant}/discovery/v2.0/keys"


def entra_config(*, client_id: str, tenant: str) -> EntraConfig | None:
    """None 代表沒有啟用 Microsoft 登入；只填一半視為設定錯誤，不默默停用。"""
    client_id, tenant = client_id.strip().lower(), tenant.strip().lower()
    if not client_id and not tenant:
        return None
    if not client_id or not tenant:
        raise InvalidEntraConfigError("ENTRA_CLIENT_ID 與 ENTRA_TENANT_ID 要一起設定")
    return EntraConfig(client_id=client_id, tenant=tenant)


@dataclass(frozen=True)
class EntraIdentity:
    tenant: str
    # oid：使用者在該租用戶裡不變的物件 ID。不用 email／preferred_username 當身分：
    # 那兩個可以改、可以被回收給別人
    object_id: str
    display_name: str
    email: str | None
    app_roles: tuple[str, ...]


def is_trusted_issuer(*, config: EntraConfig, claims: Mapping[str, Any]) -> bool:
    """iss 要是「這個 token 所屬的租用戶」發的 v2.0 端點。

    多租用戶時 Microsoft 公布的 issuer 是範本 .../{tenantid}/v2.0，
    要用 token 自己的 tid 代入再比對；
    單一租用戶時 tid 還要等於設定的那一個，其他公司的帳號即使簽章正確也不收。
    """
    tenant = claims.get("tid")
    if not isinstance(tenant, str) or not GUID.match(tenant):
        return False
    if not config.is_multi_tenant and tenant != config.tenant:
        return False
    return claims.get("iss") == f"{LOGIN_HOST}/{tenant}/v2.0"


def is_id_token(claims: Mapping[str, Any]) -> bool:
    return claims.get("ver") == "2.0" and not any(name in claims for name in ACCESS_TOKEN_CLAIMS)


def entra_identity(claims: Mapping[str, Any]) -> EntraIdentity:
    email = claims.get("email") or claims.get("preferred_username")
    roles = claims.get("roles")
    return EntraIdentity(
        tenant=claims["tid"],
        object_id=claims["oid"],
        display_name=claims.get("name") or claims.get("preferred_username") or "Microsoft 使用者",
        email=email if isinstance(email, str) else None,
        app_roles=tuple(role for role in roles if isinstance(role, str))
        if isinstance(roles, list)
        else (),
    )


def entra_username(identity: EntraIdentity) -> str:
    """本系統的帳號名稱。由 oid 產生：不會跟示範帳號撞名，email 改了也還是同一個人。"""
    return f"entra-{identity.object_id}"


def entra_role(*, identity: EntraIdentity, config: EntraConfig, role_map: Mapping[str, str]) -> str:
    """多租用戶時一律是一般同仁。

    App Role 是在「使用者所屬的租用戶」裡指派的；別家公司的管理員也能在他們那邊把 SOP.Admin
    指派給自己的人，email 也一樣由對方的目錄決定。只有自己的租用戶給的角色才能信。
    """
    if config.is_multi_tenant:
        return STAFF
    return external_role(app_roles=identity.app_roles, email=identity.email, role_map=role_map)
