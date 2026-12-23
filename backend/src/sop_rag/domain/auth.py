"""角色、權限與密碼雜湊的規則。全部是純函式。

權限是一張「角色 → 能做的事」的對照表：要知道誰能做什麼看這裡就好，
路由、工具、SQL 都只問這張表，不各自寫 if role == ...。
"""

import hashlib
import hmac
from collections.abc import Sequence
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

# scrypt 的成本參數（OWASP 建議的最低組合之一）；調高要連同資料庫裡的雜湊一起重算
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
HASH_BYTES = 32


class InvalidAudienceError(ValueError):
    """文件的可見角色不合規則。"""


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
