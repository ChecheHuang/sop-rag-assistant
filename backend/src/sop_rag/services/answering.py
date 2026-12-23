"""回答問題：向量化問題 → 混合檢索 → 門檻判斷 → Claude 串流回答 → 對應引用。"""

from collections.abc import Iterator

import psycopg

from sop_rag.domain.events import (
    AnswerCitations,
    AnswerDelta,
    AnswerEvent,
    LlmFinished,
    LlmStarted,
)
from sop_rag.domain.prompting import NO_ANSWER, build_user_message, citations_for
from sop_rag.domain.tools import TokenUsage
from sop_rag.services.generation import Generator
from sop_rag.services.ingestion import Embedder
from sop_rag.services.retrieval import Reranker, find_relevant_hits


def answer_question(
    *,
    conn: psycopg.Connection,
    question: str,
    embed: Embedder,
    generate: Generator,
    rerank: Reranker,
    role: str,
    top_k: int,
    min_score: float,
) -> Iterator[AnswerEvent]:
    hits = find_relevant_hits(
        conn=conn,
        question=question,
        embed=embed,
        rerank=rerank,
        role=role,
        top_k=top_k,
        min_score=min_score,
    )
    if not hits:
        # 沒有夠相關的切塊就不呼叫 Claude：省錢，也杜絕模型自己編答案
        yield AnswerDelta(NO_ANSWER)
        yield AnswerCitations([])
        return
    parts: list[str] = []
    yield LlmStarted()
    for item in generate(build_user_message(question=question, hits=hits)):
        if isinstance(item, TokenUsage):
            yield LlmFinished(item)
        else:
            parts.append(item)
            yield AnswerDelta(item)
    yield AnswerCitations(citations_for(answer="".join(parts), hits=hits))
