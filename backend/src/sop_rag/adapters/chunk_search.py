"""從 chunks 資料表找出與問題相關的切塊。"""

from collections.abc import Sequence

import psycopg
from pgvector import Vector

from sop_rag.domain.retrieval import Hit

SELECT_HIT = (
    "SELECT c.id, c.document_id, d.filename, c.content, c.source,"
    "       1 - (c.embedding <=> %(embedding)s) AS score"
)


def vector_search(*, conn: psycopg.Connection, embedding: Sequence[float], limit: int) -> list[Hit]:
    # <=> 是 cosine 距離（0～2），1 - 距離 = cosine 相似度；ORDER BY 距離才用得到 HNSW 索引
    rows = conn.execute(
        f"{SELECT_HIT}"
        " FROM chunks c JOIN documents d ON d.id = c.document_id"
        " ORDER BY c.embedding <=> %(embedding)s"
        " LIMIT %(limit)s",
        {"embedding": Vector(list(embedding)), "limit": limit},
    ).fetchall()
    return [Hit(*row) for row in rows]


def keyword_search(
    *,
    conn: psycopg.Connection,
    question: str,
    terms: Sequence[str],
    embedding: Sequence[float],
    limit: int,
) -> list[Hit]:
    """依切塊包含幾個代碼排序，同分再用 pg_trgm 的 word_similarity 比整句問題。

    代碼用 ILIKE 精確比對而不是 trigram 模糊比對：PN-1001-A 與 PN-2002-B 的 trigram 相似度
    高達 0.8，模糊比對會把別的料號撈進來。ILIKE '%…%' 一樣由 pg_trgm 的 GIN 索引加速。
    """
    if not terms:
        return []
    patterns = [f"%{_escape_like(term)}%" for term in terms]
    rows = conn.execute(
        f"{SELECT_HIT}, m.matched"
        " FROM chunks c JOIN documents d ON d.id = c.document_id"
        " CROSS JOIN LATERAL ("
        "   SELECT count(*) AS matched FROM unnest(%(patterns)s::text[]) AS p"
        "   WHERE c.content ILIKE p"
        " ) m"
        " WHERE c.content ILIKE ANY(%(patterns)s::text[])"
        " ORDER BY m.matched DESC, word_similarity(%(question)s, c.content) DESC,"
        # 前兩項常常同分（同一份文件裡多處提到同一個代碼），再依向量距離與 id 決勝，
        # 否則名次取決於資料庫的列順序，每次重新匯入結果都可能不同
        "          c.embedding <=> %(embedding)s, c.id"
        " LIMIT %(limit)s",
        {
            "embedding": Vector(list(embedding)),
            "patterns": patterns,
            "question": question,
            "limit": limit,
        },
    ).fetchall()
    return [Hit(*row) for row in rows]


def _escape_like(term: str) -> str:
    # 料號裡的底線在 LIKE 是萬用字元，要跳脫才是字面比對
    return term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
