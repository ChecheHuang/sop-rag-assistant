"""兩種檢索策略：純向量、向量＋關鍵字（混合）。評估腳本會拿兩者比較。"""

from collections.abc import Sequence

import psycopg

from sop_rag.adapters import chunk_search
from sop_rag.domain.retrieval import Hit, extract_terms, reciprocal_rank_fusion, relevant_hits
from sop_rag.services.ingestion import Embedder

# 每一路先多取一些候選，合併後再取前幾名；只取 top_k 的話，另一路補上來的切塊沒有機會進榜
CANDIDATES = 20


def retrieve_vector(
    *, conn: psycopg.Connection, question: str, embedding: Sequence[float], limit: int
) -> list[Hit]:
    return chunk_search.vector_search(conn=conn, embedding=embedding, limit=limit)


def retrieve_hybrid(
    *, conn: psycopg.Connection, question: str, embedding: Sequence[float], limit: int
) -> list[Hit]:
    rankings = [
        chunk_search.vector_search(conn=conn, embedding=embedding, limit=CANDIDATES),
        chunk_search.keyword_search(
            conn=conn,
            question=question,
            terms=extract_terms(question),
            embedding=embedding,
            limit=CANDIDATES,
        ),
    ]
    return reciprocal_rank_fusion(rankings)[:limit]


def find_relevant_hits(
    *, conn: psycopg.Connection, question: str, embed: Embedder, top_k: int, min_score: float
) -> list[Hit]:
    """向量化問題 → 混合檢索 → 門檻篩選；問答與助理的搜尋工具共用。"""
    (embedding,) = embed([question])
    return relevant_hits(
        retrieve_hybrid(conn=conn, question=question, embedding=embedding, limit=top_k),
        min_score=min_score,
    )
