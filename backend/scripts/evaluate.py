"""檢索品質評估：比較「純向量」與「混合搜尋」的 Recall@k、MRR，結果寫到 eval/results.md。

    uv run python scripts/evaluate.py          # 只評估檢索（不呼叫 Claude、不花錢）
    uv run python scripts/evaluate.py --llm    # 另外用 LLM 實際回答（需要 API 金鑰）

會先把 samples/ 重新匯入資料庫（同檔名取代），確保題庫對應的文件是最新版。
"""

import argparse
import os
import sys
import time
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import psycopg

from sop_rag.adapters import db, document_store, embedding
from sop_rag.adapters.llm import LlmRateLimitError
from sop_rag.config import get_settings
from sop_rag.domain.auth import ADMIN, document_audience
from sop_rag.domain.evaluation import (
    EvalQuestion,
    first_relevant_rank,
    is_relevant,
    mean_reciprocal_rank,
    parse_questions,
    recall_at_k,
)
from sop_rag.domain.prompting import NO_ANSWER
from sop_rag.domain.retrieval import Hit, relevant_hits
from sop_rag.services.answering import AnswerCitations, AnswerDelta, answer_question
from sop_rag.services.generation import build_generator, model_name
from sop_rag.services.ingestion import ingest_document
from sop_rag.services.retrieval import retrieve_hybrid, retrieve_vector
from sop_rag.services.seeding import restricted_roles, seed_files

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS_FILE = ROOT / "eval" / "questions.toml"
RESULTS_FILE = ROOT / "eval" / "results.md"
SAMPLES_DIR = ROOT / "samples"
# MRR 只看前 10 名：排在更後面的切塊實際上不會被放進 prompt
RANK_DEPTH = 10
RECALL_KS = (1, 3, 5)
# 評估的是檢索品質，不是權限：用看得到全部文件的角色跑
EVALUATION_ROLE = ADMIN
# 超過頻率限制時等多久再重試（Gemini 免費版以分鐘計算額度）
RATE_LIMIT_WAIT_SECONDS = 60
RATE_LIMIT_RETRIES = 3

Retriever = Callable[..., list[Hit]]
STRATEGIES: dict[str, Retriever] = {"純向量": retrieve_vector, "混合搜尋": retrieve_hybrid}


@dataclass(frozen=True)
class QuestionResult:
    question: EvalQuestion
    rank: int | None  # 排序結果中第一個答案切塊的名次
    passed_gate: bool  # 門檻篩選後還剩切塊（會呼叫 Claude）
    evidence_in_context: bool  # 答案切塊有被放進 prompt


def evaluate_strategy(
    *,
    conn: psycopg.Connection,
    retrieve: Retriever,
    questions: Sequence[EvalQuestion],
    embeddings: Sequence[Sequence[float]],
) -> list[QuestionResult]:
    settings = get_settings()

    def run(question: EvalQuestion, vector: Sequence[float]) -> QuestionResult:
        ranked = retrieve(
            conn=conn,
            question=question.question,
            embedding=vector,
            role=EVALUATION_ROLE,
            limit=RANK_DEPTH,
        )
        context = relevant_hits(
            ranked[: settings.retrieval_top_k], min_score=settings.min_relevance_score
        )
        return QuestionResult(
            question=question,
            rank=first_relevant_rank(ranked, question.evidence),
            passed_gate=bool(context),
            evidence_in_context=any(is_relevant(hit, question.evidence) for hit in context),
        )

    return [run(q, v) for q, v in zip(questions, embeddings, strict=True)]


def percent(value: float) -> str:
    return f"{value * 100:.1f}%"


def retrieval_table(
    results_by_strategy: dict[str, list[QuestionResult]], *, category: str | None
) -> str:
    header = "| 策略 | " + " | ".join(f"Recall@{k}" for k in RECALL_KS) + " | MRR |"
    divider = "|---|" + "---:|" * (len(RECALL_KS) + 1)

    def row(name: str, results: list[QuestionResult]) -> str:
        ranks = [
            r.rank
            for r in results
            if r.question.is_answerable and category in (None, r.question.category)
        ]
        recalls = " | ".join(percent(recall_at_k(ranks, k=k)) for k in RECALL_KS)
        return f"| {name} | {recalls} | {mean_reciprocal_rank(ranks):.3f} |"

    return "\n".join([header, divider, *(row(n, r) for n, r in results_by_strategy.items())])


def gate_table(results_by_strategy: dict[str, list[QuestionResult]]) -> str:
    def row(name: str, results: list[QuestionResult]) -> str:
        answerable = [r for r in results if r.question.is_answerable]
        unanswerable = [r for r in results if not r.question.is_answerable]
        in_context = sum(r.evidence_in_context for r in answerable) / len(answerable)
        blocked = sum(not r.passed_gate for r in unanswerable) / len(unanswerable)
        return f"| {name} | {percent(in_context)} | {percent(blocked)} |"

    return "\n".join(
        [
            "| 策略 | 可回答題：答案切塊進入 prompt | 無答案題：門檻直接擋下（不呼叫 LLM） |",
            "|---|---:|---:|",
            *(row(n, r) for n, r in results_by_strategy.items()),
        ]
    )


def misses_table(results_by_strategy: dict[str, list[QuestionResult]]) -> str:
    names = list(results_by_strategy)
    rows = [
        f"| {results[0].question.id} | {results[0].question.question} | "
        + " | ".join(str(r.rank or "—") for r in results)
        + " |"
        for results in zip(*results_by_strategy.values(), strict=True)
        if results[0].question.is_answerable and any(r.rank != 1 for r in results)
    ]
    if not rows:
        return "所有可回答的題目，兩種策略都把答案切塊排在第 1 名。"
    header = "| 題號 | 問題 | " + " | ".join(f"{n}名次" for n in names) + " |"
    return "\n".join([header, "|---|---|" + "---:|" * len(names), *rows])


def run_llm(
    *, conn: psycopg.Connection, questions: Sequence[EvalQuestion], embed: Callable
) -> list[tuple[EvalQuestion, str, bool]]:
    """用混合搜尋＋LLM 實際回答；回傳（題目, 回答, 是否正確）。"""
    settings = get_settings()
    generate = build_generator(settings)

    def ask(question: EvalQuestion, *, attempts_left: int) -> list:
        try:
            return list(
                answer_question(
                    conn=conn,
                    question=question.question,
                    embed=embed,
                    generate=generate,
                    role=EVALUATION_ROLE,
                    top_k=settings.retrieval_top_k,
                    min_score=settings.min_relevance_score,
                )
            )
        except LlmRateLimitError:
            if attempts_left == 0:
                raise
            print(
                f"{question.id}：超過頻率限制，{RATE_LIMIT_WAIT_SECONDS} 秒後重試", file=sys.stderr
            )
            time.sleep(RATE_LIMIT_WAIT_SECONDS)
            return ask(question, attempts_left=attempts_left - 1)

    def judge(question: EvalQuestion) -> tuple[EvalQuestion, str, bool]:
        events = ask(question, attempts_left=RATE_LIMIT_RETRIES)
        answer = "".join(e.text for e in events if isinstance(e, AnswerDelta))
        citations = next(e.citations for e in events if isinstance(e, AnswerCitations))
        said_no_answer = NO_ANSWER in answer
        if not question.is_answerable:
            return question, answer, said_no_answer
        cited_evidence = any(is_relevant(c.hit, question.evidence) for c in citations)
        return question, answer, cited_evidence and not said_no_answer

    return [judge(q) for q in questions]


def llm_section(results: list[tuple[EvalQuestion, str, bool]], *, model: str) -> str:
    def rate(category: str) -> str:
        subset = [ok for q, _, ok in results if q.category == category]
        return f"| {category} | {sum(subset)}/{len(subset)} |"

    details = "\n".join(
        f"| {q.id} | {'✅' if ok else '❌'} | {answer.strip().replace(chr(10), ' ')[:80]} |"
        for q, answer, ok in results
    )
    return "\n".join(
        [
            f"## 端到端回答（混合搜尋＋{model}）",
            "",
            "可回答題：有回答、且引用到答案切塊才算對；無答案題：回「文件中沒有相關資訊」才算對。",
            "",
            "| 類別 | 正確 |",
            "|---|---:|",
            rate("一般"),
            rate("專有名詞"),
            rate("無答案"),
            "",
            "| 題號 | 結果 | 回答（前 80 字） |",
            "|---|---|---|",
            details,
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--llm", action="store_true", help="另外用 LLM 實際回答每一題（Claude 會產生 API 費用）"
    )
    args = parser.parse_args()

    settings = get_settings()
    questions = parse_questions(tomllib.loads(QUESTIONS_FILE.read_text(encoding="utf-8")))
    embed = partial(embedding.embed_texts, model_name=settings.embedding_model)

    with db.connect(settings.database_url) as conn:
        sample_files = seed_files([SAMPLES_DIR])
        access = restricted_roles(SAMPLES_DIR)
        for path in sample_files:
            ingest_document(
                conn=conn,
                filename=path.name,
                data=path.read_bytes(),
                embed=lambda t: embed(texts=t),
                allowed_roles=document_audience(access.get(path.name)),
            )
        visible = document_store.list_documents(conn=conn, role=EVALUATION_ROLE)
        others = {d.filename for d in visible} - {p.name for p in sample_files}
        if others:
            print(
                f"注意：資料庫裡還有範例以外的文件，會影響評估結果：{sorted(others)}",
                file=sys.stderr,
            )

        embeddings = embed(texts=[q.question for q in questions])
        results = {
            name: evaluate_strategy(
                conn=conn, retrieve=retrieve, questions=questions, embeddings=embeddings
            )
            for name, retrieve in STRATEGIES.items()
        }
        llm_results = (
            run_llm(conn=conn, questions=questions, embed=lambda t: embed(texts=t))
            if args.llm
            else None
        )

    counts = {c: sum(q.category == c for q in questions) for c in ("一般", "專有名詞", "無答案")}
    report = "\n".join(
        [
            "# 檢索品質評估結果",
            "",
            f"由 `scripts/evaluate.py` 產生。題庫 `eval/questions.toml` 共 {len(questions)} 題："
            + "、".join(f"{c} {n} 題" for c, n in counts.items())
            + "。",
            f"設定：embedding `{settings.embedding_model}`、top_k {settings.retrieval_top_k}、"
            f"相似度門檻 {settings.min_relevance_score}。",
            "",
            "## 檢索命中率（可回答的題目）",
            "",
            "### 全部",
            "",
            retrieval_table(results, category=None),
            "",
            "### 一般問題",
            "",
            retrieval_table(results, category="一般"),
            "",
            "### 專有名詞問題",
            "",
            retrieval_table(results, category="專有名詞"),
            "",
            "## 門檻篩選",
            "",
            gate_table(results),
            "",
            "## 答案切塊沒排第 1 名的題目",
            "",
            misses_table(results),
            *(["", llm_section(llm_results, model=model_name(settings))] if llm_results else []),
            "",
        ]
    )
    RESULTS_FILE.write_text(report, encoding="utf-8", newline="\n")
    print(report)
    print(f"已寫入 {os.path.realpath(RESULTS_FILE)}", file=sys.stderr)


if __name__ == "__main__":
    main()
