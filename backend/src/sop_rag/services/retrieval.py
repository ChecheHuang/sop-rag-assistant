"""檢索策略：純向量、向量＋關鍵字（混合）、混合後再重排序。評估腳本會拿它們比較。"""

from collections.abc import Callable, Sequence
from functools import partial

import psycopg

from sop_rag.adapters import chunk_search, reranker
from sop_rag.config import Settings
from sop_rag.domain.retrieval import (
    Hit,
    extract_terms,
    reciprocal_rank_fusion,
    relevant_hits,
    rerank_by_scores,
)
from sop_rag.services.ingestion import Embedder

# 接受 question、hits（具名），回傳重新排序後的切塊
Reranker = Callable[..., list[Hit]]

# 每一路先多取一些候選，合併後再取前幾名；只取 top_k 的話，另一路補上來的切塊沒有機會進榜
CANDIDATES = 20


def retrieve_vector(
    *, conn: psycopg.Connection, question: str, embedding: Sequence[float], role: str, limit: int
) -> list[Hit]:
    return chunk_search.vector_search(conn=conn, embedding=embedding, role=role, limit=limit)


def retrieve_hybrid(
    *, conn: psycopg.Connection, question: str, embedding: Sequence[float], role: str, limit: int
) -> list[Hit]:
    rankings = [
        chunk_search.vector_search(conn=conn, embedding=embedding, role=role, limit=CANDIDATES),
        chunk_search.keyword_search(
            conn=conn,
            question=question,
            terms=extract_terms(question),
            embedding=embedding,
            role=role,
            limit=CANDIDATES,
        ),
    ]
    return reciprocal_rank_fusion(rankings)[:limit]


def keep_order(*, question: str, hits: Sequence[Hit]) -> list[Hit]:
    """不重排序：維持混合搜尋的排名。"""
    return list(hits)


def rerank_with_model(*, model_name: str, question: str, hits: Sequence[Hit]) -> list[Hit]:
    """用 cross-encoder 重新排序。

    向量搜尋是問題和切塊各自算向量再比距離，快但粗；cross-encoder 把兩者一起讀，判斷比較準，
    但每個切塊都要跑一次模型，所以只用在已經縮小到幾十個的候選上。
    """
    scores = reranker.score_passages(
        model_name=model_name, question=question, passages=[hit.content for hit in hits]
    )
    return rerank_by_scores(hits=hits, scores=scores)


def build_reranker(settings: Settings) -> Reranker:
    if not settings.reranker_model:
        return keep_order
    return partial(rerank_with_model, model_name=settings.reranker_model)


def find_relevant_hits(
    *,
    conn: psycopg.Connection,
    question: str,
    embed: Embedder,
    rerank: Reranker,
    role: str,
    top_k: int,
    min_score: float,
) -> list[Hit]:
    """向量化問題 → 混合檢索（只找這個角色看得到的文件）→ 門檻篩選 → 重排序 → 取前 top_k 名。

    問答與助理的搜尋工具共用。先篩選再排：不相關的候選若先佔了名額、之後才被門檻丟掉，
    交給模型的切塊就會少於 top_k，排在後面的相關切塊反而進不來。
    """
    (embedding,) = embed([question])
    candidates = retrieve_hybrid(
        conn=conn, question=question, embedding=embedding, role=role, limit=CANDIDATES
    )
    relevant = relevant_hits(candidates, min_score=min_score)
    return rerank(question=question, hits=relevant)[:top_k]
