"""回答問題：（有歷史時先改寫追問）→ 向量化問題 → 混合檢索 → 門檻判斷 → LLM 串流回答 → 對應引用
→ 逐句檢查回答有沒有被引用的片段支持。"""

import logging
from collections.abc import Generator as PyGenerator
from collections.abc import Iterator, Sequence

import psycopg

from sop_rag.adapters.llm import LlmError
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
    FaithfulnessChecked,
    FaithfulnessFailed,
    FaithfulnessStarted,
    LlmFinished,
    LlmStarted,
    QuestionRewritten,
)
from sop_rag.domain.faithfulness import (
    InvalidVerdictError,
    answer_sentences,
    build_check_message,
    needs_check,
    parse_verdict,
)
from sop_rag.domain.prompting import NO_ANSWER, citations_for
from sop_rag.domain.retrieval import Hit
from sop_rag.domain.tools import TokenUsage
from sop_rag.services.generation import Generator
from sop_rag.services.ingestion import Embedder
from sop_rag.services.retrieval import Reranker, find_relevant_hits

logger = logging.getLogger(__name__)


def answer_question(
    *,
    conn: psycopg.Connection,
    question: str,
    history: Sequence[HistoryTurn] = (),
    embed: Embedder,
    generate: Generator,
    rewrite: Generator,
    check: Generator,
    rerank: Reranker,
    role: str,
    top_k: int,
    min_score: float,
) -> Iterator[AnswerEvent]:
    recent = recent_history(history)
    standalone = yield from _rewritten(rewrite=rewrite, history=recent, question=question)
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
    answer = "".join(parts)
    citations = citations_for(answer=answer, hits=hits)
    yield AnswerCitations(citations)
    if needs_check(answer):
        yield from _check_faithfulness(check=check, answer=answer, hits=hits)


def _rewritten(
    *, rewrite: Generator, history: Sequence[HistoryTurn], question: str
) -> PyGenerator[AnswerEvent, None, str]:
    """有歷史時把追問改寫成獨立問題，回傳拿去檢索的問題；沒有歷史就是原句，不呼叫 LLM。

    改寫失敗（LLM 錯誤，例如 Ollama 碰到輸出上限）或結果不合格時退回原句，跟 Claude、Gemini
    被輸出上限截斷時的結果一致；rewritten 事件照樣送出，畫面上看得到實際拿去檢索的是原句。
    改寫要整段收完才能檢索，這段時間沒有事件往外送：使用者若在這時關掉頁面，
    要等改寫回來、送出下一個事件時才會發現。輸出上限（REWRITE_MAX_TOKENS）讓這段等待有上限。
    """
    if not history:
        return question
    try:
        # 「那 B 料號呢？」直接拿去檢索會找不到東西，先請 LLM 補上前文指的是什麼
        text = yield from _complete(
            rewrite, message=build_rewrite_message(history=history, question=question)
        )
    except LlmError as error:
        logger.warning("改寫追問失敗，改用原句檢索：%s", error)
        text = ""
    standalone = parse_rewritten(text, fallback=question)
    yield QuestionRewritten(standalone)
    return standalone


def _check_faithfulness(
    *, check: Generator, answer: str, hits: Sequence[Hit]
) -> Iterator[AnswerEvent]:
    """回答已經送完才檢查，所以檢查失敗不能讓整題變成失敗。

    改送 FaithfulnessFailed，前端顯示「未檢查」，原因留在 log。
    """
    sentences = answer_sentences(answer, count=len(hits))
    if not sentences:
        return
    yield FaithfulnessStarted()
    parts: list[str] = []
    usage = TokenUsage()
    try:
        for item in check(build_check_message(sentences=sentences, hits=hits)):
            if isinstance(item, TokenUsage):
                usage = item
            else:
                parts.append(item)
        report = parse_verdict("".join(parts), sentences=sentences)
    except (LlmError, InvalidVerdictError) as error:
        logger.warning("忠實度檢查失敗：%s", error)
        yield FaithfulnessFailed(str(error))
        return
    yield FaithfulnessChecked(report=report, usage=usage)


def _complete(generate: Generator, *, message: str) -> PyGenerator[AnswerEvent, None, str]:
    """呼叫一次 LLM、收齊文字（不往外送），只送出計次與用量的事件；回傳完整的文字。"""
    parts: list[str] = []
    yield LlmStarted()
    for item in generate(message):
        if isinstance(item, TokenUsage):
            yield LlmFinished(item)
        else:
            parts.append(item)
    return "".join(parts)
