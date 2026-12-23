"""回答問題：（有歷史時先改寫追問）→ 向量化問題 → 混合檢索 → 門檻判斷 → LLM 串流回答 → 對應引用。"""

from collections.abc import Generator as PyGenerator
from collections.abc import Iterator, Sequence

import psycopg

from sop_rag.domain.conversation import (
    HistoryTurn,
    build_answer_message,
    build_rewrite_message,
    parse_rewritten,
    recent_history,
)
from sop_rag.domain.events import (
    AnswerCitations,
    AnswerDelta,
    AnswerEvent,
    LlmFinished,
    LlmStarted,
    QuestionRewritten,
)
from sop_rag.domain.prompting import NO_ANSWER, citations_for
from sop_rag.domain.tools import TokenUsage
from sop_rag.services.generation import Generator
from sop_rag.services.ingestion import Embedder
from sop_rag.services.retrieval import Reranker, find_relevant_hits


def answer_question(
    *,
    conn: psycopg.Connection,
    question: str,
    history: Sequence[HistoryTurn] = (),
    embed: Embedder,
    generate: Generator,
    rewrite: Generator,
    rerank: Reranker,
    role: str,
    top_k: int,
    min_score: float,
) -> Iterator[AnswerEvent]:
    recent = recent_history(history)
    standalone = question
    if recent:
        # 「那 B 料號呢？」直接拿去檢索會找不到東西，先請 LLM 補上前文指的是什麼
        rewritten = yield from _complete(
            rewrite, build_rewrite_message(history=recent, question=question)
        )
        standalone = parse_rewritten(rewritten, fallback=question)
        yield QuestionRewritten(standalone)
    hits = find_relevant_hits(
        conn=conn,
        question=standalone,
        embed=embed,
        rerank=rerank,
        role=role,
        top_k=top_k,
        min_score=min_score,
    )
    if not hits:
        # 沒有夠相關的切塊就不呼叫 LLM：省錢，也杜絕模型自己編答案
        yield AnswerDelta(NO_ANSWER)
        yield AnswerCitations([])
        return
    parts: list[str] = []
    yield LlmStarted()
    message = build_answer_message(
        history=recent, question=question, standalone=standalone, hits=hits
    )
    for item in generate(message):
        if isinstance(item, TokenUsage):
            yield LlmFinished(item)
        else:
            parts.append(item)
            yield AnswerDelta(item)
    yield AnswerCitations(citations_for(answer="".join(parts), hits=hits))


def _complete(generate: Generator, message: str) -> PyGenerator[AnswerEvent, None, str]:
    """呼叫一次 LLM、收齊文字（不往外送），只送出計次與用量的事件；回傳完整的文字。"""
    parts: list[str] = []
    yield LlmStarted()
    for item in generate(message):
        if isinstance(item, TokenUsage):
            yield LlmFinished(item)
        else:
            parts.append(item)
    return "".join(parts)
