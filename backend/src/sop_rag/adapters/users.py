"""users 資料表的讀寫。"""

from dataclasses import dataclass

import psycopg

from sop_rag.domain.auth import User


@dataclass(frozen=True)
class StoredUser:
    user: User
    # 用 Microsoft 登入建立的帳號沒有密碼
    password_hash: str | None


def find(*, conn: psycopg.Connection, username: str) -> StoredUser | None:
    row = conn.execute(
        "SELECT username, display_name, role, password_hash FROM users WHERE username = %s",
        (username,),
    ).fetchone()
    if row is None:
        return None
    *profile, password_hash = row
    return StoredUser(user=User(*profile), password_hash=password_hash)


def upsert_external(
    *,
    conn: psycopg.Connection,
    provider: str,
    tenant: str,
    subject: str,
    username: str,
    display_name: str,
    role: str,
) -> User:
    """外部身分第一次登入時建帳號，之後沿用同一個帳號，並更新姓名與角色。

    用 ON CONFLICT 一句完成：同一個人同時從兩個分頁第一次登入時，先查再寫會兩邊都查到「沒有」。
    角色每次登入都照外部身分重算：在 Entra 撤銷 App Role 後，下次登入就降回來。
    """
    row = conn.execute(
        """
        INSERT INTO users (username, display_name, role, auth_provider, external_tenant,
                           external_subject)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (auth_provider, external_tenant, external_subject)
        DO UPDATE SET display_name = EXCLUDED.display_name, role = EXCLUDED.role
        RETURNING username, display_name, role
        """,
        (username, display_name, role, provider, tenant, subject),
    ).fetchone()
    conn.commit()
    return User(*row)
