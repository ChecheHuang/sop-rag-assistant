"""角色、權限與密碼雜湊的規則。全部是純函式。

權限是一張「角色 → 能做的事」的對照表：要知道誰能做什麼看這裡就好，
路由、工具、SQL 都只問這張表，不各自寫 if role == ...。
"""

import hashlib
import hmac
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

STAFF = "staff"
ENGINEER = "engineer"
ADMIN = "admin"
ROLE_LABELS = {STAFF: "一般同仁", ENGINEER: "設備工程師", ADMIN: "文件管理員"}

# 查文件、查維修單是所有登入者都能做的事，不必列成權限
CREATE_WORK_ORDERS = "create_work_orders"
MANAGE_DOCUMENTS = "manage_documents"
VIEW_USAGE = "view_usage"
PERMISSION_LABELS = {
    CREATE_WORK_ORDERS: "開維修單",
    MANAGE_DOCUMENTS: "上傳與刪除文件",
    VIEW_USAGE: "查看使用紀錄",
}

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    STAFF: frozenset(),
    ENGINEER: frozenset({CREATE_WORK_ORDERS}),
    ADMIN: frozenset({CREATE_WORK_ORDERS, MANAGE_DOCUMENTS, VIEW_USAGE}),
}

# Microsoft 登入的角色對照：Entra 的 App Role 名稱（token 的 roles claim）→ 本系統的角色。
# ENTRA_ROLE_MAP 可以再加上或覆寫（也能用 oid 指定個人），見 parse_role_map；
# 沒對到的人一律是一般同仁
ENTRA_APP_ROLES: dict[str, str] = {"SOP.Engineer": ENGINEER, "SOP.Admin": ADMIN}
OID_PREFIX = "oid:"
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# scrypt 的成本參數（OWASP 建議的最低組合之一）；調高要連同資料庫裡的雜湊一起重算
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
HASH_BYTES = 32


class InvalidAudienceError(ValueError):
    """文件的可見角色不合規則。"""


class InvalidRoleMapError(ValueError):
    """ENTRA_ROLE_MAP 的格式不對，或對到不存在的角色。"""


@dataclass(frozen=True)
class User:
    username: str
    display_name: str
    role: str


def can(user: User, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(user.role, frozenset())


def roles_with(permission: str) -> list[str]:
    return [role for role, permissions in ROLE_PERMISSIONS.items() if permission in permissions]


def document_audience(roles: Sequence[str] | None) -> tuple[str, ...] | None:
    """文件限定給哪些角色看；None 代表所有登入者都能看。

    限定時一律把文件管理員加進去：管理員看不到的文件就沒有人能刪或改版。
    """
    if not roles:
        return None
    unknown = [role for role in roles if role not in ROLE_LABELS]
    if unknown:
        raise InvalidAudienceError(f"沒有這種角色：{'、'.join(unknown)}")
    return tuple(role for role in ROLE_LABELS if role in {*roles, ADMIN})


def highest_role(roles: Sequence[str]) -> str | None:
    """權限最大的角色；ROLE_LABELS 依權限由小到大排列。"""
    ranked = [role for role in ROLE_LABELS if role in roles]
    return ranked[-1] if ranked else None


def parse_role_map(text: str) -> dict[str, str]:
    """「SOP.Reviewer=engineer, oid:<使用者物件 ID>=admin」→ 對照表。

    oid: 開頭的是單一使用者（Entra 的物件 ID，GUID）；其餘是 App Role 名稱，大小寫照 Entra 的定義。
    不收 email：Entra 的 email／UPN 可以被改、被回收，來賓帳號的 email 由對方決定，
    Microsoft 也明說不能拿來做授權。
    """
    entries = [entry.strip() for entry in text.split(",") if entry.strip()]
    pairs = [(key.strip(), sep, role.strip()) for key, sep, role in map(_split_entry, entries)]
    malformed = [key for key, sep, role in pairs if not sep or not key or not role]
    if malformed:
        raise InvalidRoleMapError(f"ENTRA_ROLE_MAP 要寫成「名稱=角色」：{'、'.join(malformed)}")
    emails = [key for key, _, _ in pairs if "@" in key]
    if emails:
        raise InvalidRoleMapError(
            f"ENTRA_ROLE_MAP 不能用 email 對照（改用 oid:<物件 ID>）：{'、'.join(emails)}"
        )
    mapping = {_role_map_key(key): role for key, _, role in pairs}
    bad_oids = [key for key in mapping if key.startswith(OID_PREFIX) and not _is_oid_key(key)]
    if bad_oids:
        raise InvalidRoleMapError(f"ENTRA_ROLE_MAP 的 oid 要是 GUID：{'、'.join(bad_oids)}")
    unknown = sorted({role for role in mapping.values() if role not in ROLE_LABELS})
    if unknown:
        raise InvalidRoleMapError(f"ENTRA_ROLE_MAP 有不存在的角色：{'、'.join(unknown)}")
    return mapping


def _split_entry(entry: str) -> tuple[str, str, str]:
    return entry.partition("=")


def _role_map_key(key: str) -> str:
    return key.lower() if key.lower().startswith(OID_PREFIX) else key


def _is_oid_key(key: str) -> bool:
    return bool(GUID.match(key.removeprefix(OID_PREFIX)))


def oid_key(object_id: str) -> str:
    return f"{OID_PREFIX}{object_id.lower()}"


def external_role(*, app_roles: Sequence[str], object_id: str, role_map: Mapping[str, str]) -> str:
    """外部登入者的角色：先看 App Role，沒有對到才看個別指定的 oid，都沒有就是一般同仁。

    App Role 優先：它是在 Entra 指派的，離職、調職時管理員在那邊撤銷就生效；
    oid 只是沒設定 App Role 時的簡便做法。對到多個 App Role 時取權限最大的。
    """
    by_app_role = highest_role([role_map[name] for name in app_roles if name in role_map])
    return by_app_role or role_map.get(oid_key(object_id)) or STAFF


def hash_password(*, password: str, salt: bytes) -> str:
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=HASH_BYTES
    )
    return f"{salt.hex()}${digest.hex()}"


def is_correct_password(*, password: str, stored: str) -> bool:
    salt_hex, _, _ = stored.partition("$")
    try:
        expected = hash_password(password=password, salt=bytes.fromhex(salt_hex))
    except ValueError:
        return False
    # 逐字元比對會因為「錯在第幾個字」而花不同時間，可被用來猜雜湊；compare_digest 花的時間固定
    return hmac.compare_digest(expected, stored)
