"""users 資料表的讀取。"""

from dataclasses import dataclass

import psycopg

from sop_rag.domain.auth import User


@dataclass(frozen=True)
class StoredUser:
    user: User
    password_hash: str


def find(*, conn: psycopg.Connection, username: str) -> StoredUser | None:
    row = conn.execute(
        "SELECT username, display_name, role, password_hash FROM users WHERE username = %s",
        (username,),
    ).fetchone()
    if row is None:
        return None
    *profile, password_hash = row
    return StoredUser(user=User(*profile), password_hash=password_hash)
