import psycopg
from pgvector.psycopg import register_vector


def connect(database_url: str) -> psycopg.Connection:
    conn = psycopg.connect(database_url)
    # 讓 psycopg 能直接收發 vector 欄位（Python list／numpy array ↔ pgvector）
    register_vector(conn)
    return conn


def is_alive(conn: psycopg.Connection) -> bool:
    return conn.execute("SELECT 1").fetchone() == (1,)
