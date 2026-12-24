"""檢索品質評估，結果寫到 eval/results.md。

比較三件事：
- 檢索策略：純向量、混合搜尋、混合搜尋後再用 cross-encoder 重排序（兩個模型）
- 每種策略每題多花多少時間
- 切塊大小：用不同的上限重新切塊，看命中率怎麼變

    uv run python scripts/evaluate.py          # 評估檢索（不呼叫 LLM），寫到 eval/results.md
    uv run python scripts/evaluate.py --llm    # 改用 LLM 實際回答，寫到 eval/llm_results.md
    uv run python scripts/evaluate.py --followups  # 多輪追問的檢索，更新 eval/results.md 最後一節
    uv run python scripts/evaluate.py --tamper     # 只重跑竄改測試，更新 eval/llm_results.md 那一節

呼叫 LLM 的部分會限速（--rpm，預設每分鐘 10 次），超過頻率限制或暫時失敗時等一下再重試。

會先把 samples/ 與 library/ 重新匯入資料庫（同檔名取代），確保題庫對應的文件是最新版。
第一次跑會下載兩個重排序模型（共約 3.4GB）。切塊比較會用不同的上限重新匯入，量完再用預設值匯入一次。
在筆電的 CPU 上整個跑完約 40 分鐘，大部分花在重排序。
"""

import argparse
import os
import sys
import time
import tomllib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from statistics import mean

import psycopg

from sop_rag.adapters import db, document_store, embedding
from sop_rag.adapters.llm import LlmError, LlmRateLimitError
from sop_rag.config import get_settings
from sop_rag.domain.auth import ADMIN, document_audience
from sop_rag.domain.chunking import DEFAULT_MAX_CHARS, DEFAULT_OVERLAP
from sop_rag.domain.conversation import build_rewrite_message, parse_rewritten
from sop_rag.domain.evaluation import (
    GRADER_SYSTEM_PROMPT,
    TAMPER_OFFSET,
    TAMPER_TARGETS,
    EvalQuestion,
    FollowUp,
    GradedClaim,
    TamperTarget,
    build_grader_message,
    concatenated_question,
    faithfulness_score,
    first_relevant_rank,
    is_relevant,
    mean_reciprocal_rank,
    parse_followups,
    parse_graded_claims,
    parse_questions,
    recall_at_k,
    tampered_answer,
)
from sop_rag.domain.events import FaithfulnessChecked, FaithfulnessFailed
from sop_rag.domain.faithfulness import (
    InvalidVerdictError,
    answer_sentences,
    build_check_message,
    needs_check,
    parse_verdict,
)
from sop_rag.domain.prompting import NO_ANSWER, build_user_message
from sop_rag.domain.retrieval import Hit, relevant_hits
from sop_rag.services.answering import AnswerCitations, AnswerDelta, answer_question
from sop_rag.services.generation import (
    Generator,
    build_checker,
    build_generator,
    build_prompted,
    build_rewriter,
    model_name,
)
from sop_rag.services.ingestion import Embedder, ingest_document
from sop_rag.services.retrieval import (
    CANDIDATES,
    find_relevant_hits,
    keep_order,
    rerank_with_model,
    retrieve_hybrid,
    retrieve_vector,
)
from sop_rag.services.seeding import restricted_roles, seed_files

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS_FILE = ROOT / "eval" / "questions.toml"
FOLLOWUPS_FILE = ROOT / "eval" / "followups.toml"
RESULTS_FILE = ROOT / "eval" / "results.md"
LLM_RESULTS_FILE = ROOT / "eval" / "llm_results.md"
# 評估用的文件就是預設資料：虛構的工廠 SOP 加上讀書筆記
CORPUS_DIRS = (ROOT / "samples", ROOT / "library")
# MRR 只看前 10 名：排在更後面的切塊實際上不會被放進 prompt
RANK_DEPTH = 10
RECALL_KS = (1, 3, 5)
# 評估的是檢索品質，不是權限：用看得到全部文件的角色跑
EVALUATION_ROLE = ADMIN
# 超過頻率限制時等多久再重試（Gemini 免費版以分鐘計算額度）
RATE_LIMIT_WAIT_SECONDS = 60
# 其他暫時性錯誤（例如 Gemini 偶爾回 503）等多久再重試
TRANSIENT_WAIT_SECONDS = 10
LLM_RETRIES = 3
# 每分鐘最多呼叫幾次 LLM；Gemini 免費版的上限依模型不同，預設抓保守一點
DEFAULT_REQUESTS_PER_MINUTE = 10
FOLLOWUP_HEADING = "## 多輪追問"
TAMPER_HEADING = "## 竄改測試：檢查抓不抓得到講錯的數字"
FOLLOWUP_STRATEGIES = ("追問原句", "前文問題＋追問", "LLM 改寫（預設）")

# 拿來比較的重排序模型：v2-m3 較大較準，base 約一半大小
RERANKER_MODELS = {"v2-m3": "BAAI/bge-reranker-v2-m3", "base": "BAAI/bge-reranker-base"}
# 切塊上限（字）；重疊維持預設的比例
CHUNK_SIZES = (150, 300, DEFAULT_MAX_CHARS, 800)
OVERLAP_RATIO = DEFAULT_OVERLAP / DEFAULT_MAX_CHARS
HYBRID = "混合搜尋"

Retriever = Callable[..., list[Hit]]


def retrieve_reranked(
    *,
    model_name: str,
    conn: psycopg.Connection,
    question: str,
    embedding: Sequence[float],
    role: str,
    limit: int,
) -> list[Hit]:
    candidates = retrieve_hybrid(
        conn=conn, question=question, embedding=embedding, role=role, limit=CANDIDATES
    )
    return rerank_with_model(model_name=model_name, question=question, hits=candidates)[:limit]


STRATEGIES: dict[str, Retriever] = {
    "純向量": retrieve_vector,
    HYBRID: retrieve_hybrid,
    **{
        f"混合＋重排序（{label}）": partial(retrieve_reranked, model_name=model_name)
        for label, model_name in RERANKER_MODELS.items()
    },
}


@dataclass(frozen=True)
class QuestionResult:
    question: EvalQuestion
    rank: int | None  # 排序結果中第一個答案切塊的名次
    passed_gate: bool  # 門檻篩選後還剩切塊（會呼叫 Claude）
    evidence_in_context: bool  # 答案切塊有被放進 prompt
    seconds: float  # 這一題檢索花的時間（不含把問題向量化）
    top_score: float | None  # 第 1 名的分數：有重排序是重排序分數，否則是向量相似度


class Pacer:
    """讓所有 LLM 呼叫之間至少隔 60 / 每分鐘次數 秒。評估是單一執行緒，所以不必加鎖。"""

    def __init__(self, requests_per_minute: int) -> None:
        self.interval = 60 / requests_per_minute
        self.next_at = 0.0

    def wait(self) -> None:
        now = time.monotonic()
        if now < self.next_at:
            time.sleep(self.next_at - now)
        self.next_at = max(now, self.next_at) + self.interval


def paced(generate: Generator, *, pacer: Pacer) -> Generator:
    """先限速再呼叫，失敗時等一下重試；整段收完才交出去（評估不需要逐字串流）。"""

    def call(message: str, *, attempts_left: int = LLM_RETRIES) -> Iterator:
        pacer.wait()
        try:
            return iter(list(generate(message)))
        except LlmError as error:
            if attempts_left == 0:
                raise
            wait = (
                RATE_LIMIT_WAIT_SECONDS
                if isinstance(error, LlmRateLimitError)
                else TRANSIENT_WAIT_SECONDS
            )
            print(f"LLM 呼叫失敗（{error}），{wait} 秒後重試", file=sys.stderr)
            time.sleep(wait)
            return call(message, attempts_left=attempts_left - 1)

    return call


def evaluate_strategy(
    *,
    conn: psycopg.Connection,
    retrieve: Retriever,
    questions: Sequence[EvalQuestion],
    embeddings: Sequence[Sequence[float]],
) -> list[QuestionResult]:
    settings = get_settings()

    def run(question: EvalQuestion, vector: Sequence[float]) -> QuestionResult:
        started = time.perf_counter()
        ranked = retrieve(
            conn=conn,
            question=question.question,
            embedding=vector,
            role=EVALUATION_ROLE,
            limit=RANK_DEPTH,
        )
        seconds = time.perf_counter() - started
        top = ranked[0] if ranked else None
        # 與 find_relevant_hits 相同：先過門檻再取前 top_k 名
        context = relevant_hits(ranked, min_score=settings.min_relevance_score)[
            : settings.retrieval_top_k
        ]
        return QuestionResult(
            question=question,
            rank=first_relevant_rank(ranked, question.evidence),
            passed_gate=bool(context),
            evidence_in_context=any(is_relevant(hit, question.evidence) for hit in context),
            seconds=seconds,
            top_score=top and (top.score if top.rerank_score is None else top.rerank_score),
        )

    # 先跑一題不計時：第一次呼叫要載入模型，會把平均拉高
    run(questions[0], embeddings[0])
    return [run(q, v) for q, v in zip(questions, embeddings, strict=True)]


def latency_table(results_by_strategy: dict[str, list[QuestionResult]]) -> str:
    def row(name: str, results: list[QuestionResult]) -> str:
        times = sorted(r.seconds for r in results)
        return f"| {name} | {mean(times) * 1000:.0f} | {times[-1] * 1000:.0f} |"

    return "\n".join(
        [
            "| 策略 | 平均每題（毫秒） | 最慢的一題（毫秒） |",
            "|---|---:|---:|",
            *(row(n, r) for n, r in results_by_strategy.items()),
        ]
    )


def separation_table(results_by_strategy: dict[str, list[QuestionResult]]) -> str:
    """第 1 名的分數能不能分出「文件有答案」與「文件沒答案」。

    兩群分數不重疊，才能只靠一個門檻擋掉無答案的問題。
    """

    def row(name: str, results: list[QuestionResult]) -> str:
        answerable = [r.top_score for r in results if r.question.is_answerable and r.top_score]
        unanswerable = [
            r.top_score for r in results if not r.question.is_answerable and r.top_score
        ]
        overlapping = sum(score <= max(unanswerable) for score in answerable)
        return (
            f"| {name} | {min(answerable):.2f}～{max(answerable):.2f} | "
            f"{min(unanswerable):.2f}～{max(unanswerable):.2f} | "
            f"{overlapping}/{len(answerable)} |"
        )

    return "\n".join(
        [
            "| 策略 | 可回答題的第 1 名分數 | 無答案題的第 1 名分數 | 可回答題落在無答案題範圍內 |",
            "|---|---|---|---:|",
            *(row(n, r) for n, r in results_by_strategy.items()),
        ]
    )


def ingest_corpus(*, conn: psycopg.Connection, embed: Embedder, max_chars: int) -> list[Path]:
    files = seed_files(CORPUS_DIRS)
    for path in files:
        ingest_document(
            conn=conn,
            filename=path.name,
            data=path.read_bytes(),
            embed=embed,
            allowed_roles=document_audience(restricted_roles(path.parent).get(path.name)),
            max_chars=max_chars,
            overlap=round(max_chars * OVERLAP_RATIO),
        )
    return files


def chunking_table(
    *,
    conn: psycopg.Connection,
    embed: Embedder,
    questions: Sequence[EvalQuestion],
    embeddings: Sequence[Sequence[float]],
) -> str:
    """用不同的切塊上限重新匯入並量混合搜尋。

    匯入會提交（replace_document 自己開交易），所以最後要用預設值再匯入一次，把資料庫還原。
    """

    def row(max_chars: int) -> str:
        ingest_corpus(conn=conn, embed=embed, max_chars=max_chars)
        chunk_count = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        results = evaluate_strategy(
            conn=conn, retrieve=retrieve_hybrid, questions=questions, embeddings=embeddings
        )
        ranks = [r.rank for r in results if r.question.is_answerable]
        in_context = sum(r.evidence_in_context for r in results if r.question.is_answerable)
        label = f"{max_chars}（預設）" if max_chars == DEFAULT_MAX_CHARS else str(max_chars)
        return (
            f"| {label} | {chunk_count} | {percent(recall_at_k(ranks, k=1))} | "
            f"{percent(recall_at_k(ranks, k=3))} | {mean_reciprocal_rank(ranks):.3f} | "
            f"{percent(in_context / len(ranks))} |"
        )

    rows = [row(size) for size in CHUNK_SIZES]
    ingest_corpus(conn=conn, embed=embed, max_chars=DEFAULT_MAX_CHARS)
    conn.commit()
    return "\n".join(
        [
            "| 切塊上限（字） | 切塊數 | Recall@1 | Recall@3 | MRR | 答案切塊進入 prompt |",
            "|---:|---:|---:|---:|---:|---:|",
            *rows,
        ]
    )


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
        return "所有可回答的題目，每種策略都把答案切塊排在第 1 名。"
    header = "| 題號 | 問題 | " + " | ".join(f"{n}名次" for n in names) + " |"
    return "\n".join([header, "|---|---|" + "---:|" * len(names), *rows])


@dataclass(frozen=True)
class TamperResult:
    # 檢查的輸出格式不對時是 None（不計入偵測率，另外列出次數）
    is_detected: bool | None
    # 沒改過的句子被標成沒依據的句數（誤報）
    false_flags: int


@dataclass(frozen=True)
class LlmResult:
    question: EvalQuestion
    answer: str
    is_correct: bool
    # 答案切塊有沒有被放進 prompt（檢索有沒有撈到）；無答案題是 False
    evidence_in_context: bool
    # 線上的逐句檢查：拒答時沒有檢查是 None
    check: FaithfulnessChecked | FaithfulnessFailed | None
    # 評分者的判定；拒答不評分是 None，評分失敗時 claims 是 None、grade_error 有原因
    claims: tuple[GradedClaim, ...] | None
    grade_error: str | None
    # 竄改測試：把一句的數字改掉後再檢查一次，依竄改哪種句子（TamperTarget.label）分開；
    # 沒做的（沒檢查、沒有這種含數字的句子）不在裡面
    tampers: Mapping[str, TamperResult] = field(default_factory=dict)


def timed(generate: Generator, *, durations: list[float]) -> Generator:
    """記下每次成功呼叫花的秒數（不含限速的等待），用來算檢查多花多少時間。"""

    def call(message: str) -> Iterator:
        started = time.perf_counter()
        items = list(generate(message))
        durations.append(time.perf_counter() - started)
        return iter(items)

    return call


def check_tampered(
    *, answer: str, hits: Sequence[Hit], check: Generator, target: TamperTarget
) -> TamperResult | None:
    """竄改回答裡一個帶單位的數字再檢查一次；沒有可以改的數字回 None（那一題不做）。"""
    tampered = tampered_answer(
        answer, sentences=answer_sentences(answer, count=len(hits)), target=target
    )
    if tampered is None:
        return None
    sentences = answer_sentences(tampered.answer, count=len(hits))
    output = check(build_check_message(sentences=sentences, hits=hits))
    text = "".join(item for item in output if isinstance(item, str))
    try:
        report = parse_verdict(text, sentences=sentences)
    except InvalidVerdictError as error:
        print(f"竄改測試的檢查格式不對：{error}", file=sys.stderr)
        return TamperResult(is_detected=None, false_flags=0)
    flagged = {s.text for s in report.unsupported}
    return TamperResult(
        is_detected=tampered.sentence in flagged,
        false_flags=len(flagged - {tampered.sentence}),
    )


def check_all_tampers(
    *, answer: str, hits: Sequence[Hit], check: Generator
) -> dict[str, TamperResult]:
    """每種竄改各做一次（各自從原本的回答改），沒有可改的句子的那種不做。"""
    results = {
        target.label: check_tampered(answer=answer, hits=hits, check=check, target=target)
        for target in TAMPER_TARGETS
    }
    return {label: result for label, result in results.items() if result is not None}


def run_tamper(
    *, conn: psycopg.Connection, questions: Sequence[EvalQuestion], embed: Callable, pacer: Pacer
) -> tuple[dict[str, list[TamperResult]], int]:
    """只跑竄改測試：重新回答每一題（跟 /ask 單輪同一份訊息），有可改的數字就竄改後檢查。

    不跑評分者與原本的線上檢查，省下一半以上的 LLM 呼叫。
    回傳（竄改的結果, 跑完的題數）；額度用完時停下來，題數會少於題庫。
    """
    settings = get_settings()
    generate = paced(build_generator(settings), pacer=pacer)
    check = paced(build_checker(settings), pacer=pacer)

    def run(question: EvalQuestion) -> dict[str, TamperResult]:
        hits = find_relevant_hits(
            conn=conn,
            question=question.question,
            embed=embed,
            rerank=keep_order,
            role=EVALUATION_ROLE,
            top_k=settings.retrieval_top_k,
            min_score=settings.min_relevance_score,
        )
        if not hits:
            return {}
        output = generate(build_user_message(question=question.question, hits=hits))
        answer = "".join(item for item in output if isinstance(item, str))
        result = (
            check_all_tampers(answer=answer, hits=hits, check=check) if needs_check(answer) else {}
        )
        print(f"{question.id} 完成", file=sys.stderr)
        return result

    results: dict[str, list[TamperResult]] = {target.label: [] for target in TAMPER_TARGETS}
    completed = 0
    for question in questions:
        try:
            result = run(question)
        except LlmError as error:
            print(f"{question.id} 重試後仍失敗，停在這裡：{error}", file=sys.stderr)
            break
        completed += 1
        results = {
            label: [*done, result[label]] if label in result else done
            for label, done in results.items()
        }
    return results, completed


def tamper_section(attempted: Mapping[str, Sequence[TamperResult]], *, note: str) -> list[str]:
    """偵測率的分母是全部竄改過的回答；檢查失敗算沒標出，另外列出次數，不從分母拿掉。

    attempted 依 TamperTarget.label 分開，每種竄改一欄。
    """
    results = [attempted.get(target.label, []) for target in TAMPER_TARGETS]

    def detection(done: Sequence[TamperResult]) -> str:
        detected = sum(t.is_detected is True for t in done)
        rate = f"（{percent(detected / len(done))}）" if done else ""
        return f"{detected}/{len(done)}{rate}"

    def row(name: str, value: Callable[[Sequence[TamperResult]], object]) -> str:
        return f"| {name} | " + " | ".join(str(value(done)) for done in results) + " |"

    targets = "；".join(f"{t.label}：{t.description}" for t in TAMPER_TARGETS)
    return [
        TAMPER_HEADING,
        "",
        "題庫的自然回答幾乎都忠實，只看它們量不出檢查的偵測率。所以對每個檢查過的回答，"
        f"把一句裡第一個帶單位的數字加 {TAMPER_OFFSET}（例如 500 小時 → 507 小時），"
        "其他不動，再交給線上檢查一次（`domain/evaluation.py` 的 `tampered_answer`）。"
        f"改哪一句分兩種，各自從原本的回答改、分開檢查（{targets}）。"
        "回答裡沒有這種含數字的句子，那一題就不做那一種。"
        "條列序號、章節、型號與料號裡的數字不改。" + note,
        "",
        "| 項目 | " + " | ".join(t.label for t in TAMPER_TARGETS) + " |",
        "|---|" + "---:|" * len(TAMPER_TARGETS),
        row("竄改的回答", len),
        row("被改的那一句被標出來", detection),
        row(
            "其中檢查本身失敗（輸出格式不對，算沒標出）",
            lambda done: sum(t.is_detected is None for t in done),
        ),
        row(
            "同時把沒改的句子標成沒依據（誤報）的回答",
            lambda done: sum(t.false_flags > 0 for t in done),
        ),
        "",
    ]


def run_llm(
    *,
    conn: psycopg.Connection,
    questions: Sequence[EvalQuestion],
    embed: Callable,
    pacer: Pacer,
    check_seconds: list[float],
) -> list[LlmResult]:
    """用混合搜尋＋LLM 實際回答，線上的逐句檢查照常跑，再請評分者評回答的忠實度。"""
    settings = get_settings()
    generate = paced(build_generator(settings), pacer=pacer)
    # 題庫都是單輪問題，不會用到改寫
    rewrite = paced(build_rewriter(settings), pacer=pacer)
    check = paced(timed(build_checker(settings), durations=check_seconds), pacer=pacer)
    grade = paced(build_prompted(settings=settings, system=GRADER_SYSTEM_PROMPT), pacer=pacer)

    def graded(
        *, answer: str, hits: Sequence[Hit]
    ) -> tuple[tuple[GradedClaim, ...] | None, str | None]:
        output = grade(build_grader_message(answer=answer, hits=hits))
        text = "".join(item for item in output if isinstance(item, str))
        try:
            return parse_graded_claims(text), None
        except InvalidVerdictError as error:
            print(f"評分失敗：{error}：{text[:200]}", file=sys.stderr)
            return None, str(error)

    def run(question: EvalQuestion) -> LlmResult:
        common = {
            "conn": conn,
            "question": question.question,
            "embed": embed,
            "rerank": keep_order,
            "role": EVALUATION_ROLE,
            "top_k": settings.retrieval_top_k,
            "min_score": settings.min_relevance_score,
        }
        # 跟 answer_question 裡的檢索同一組參數，結果相同；另外取一次才知道交給模型的是哪些片段
        hits = find_relevant_hits(**common)
        events = list(answer_question(**common, generate=generate, rewrite=rewrite, check=check))
        answer = "".join(e.text for e in events if isinstance(e, AnswerDelta))
        citations = next(e.citations for e in events if isinstance(e, AnswerCitations))
        said_no_answer = NO_ANSWER in answer
        check_result = next(
            (e for e in events if isinstance(e, FaithfulnessChecked | FaithfulnessFailed)), None
        )
        # 拒答不評分；線上檢查有跑（不論成敗）就代表模型有作答
        claims, grade_error = (
            graded(answer=answer, hits=hits) if check_result is not None else (None, None)
        )
        tampers = (
            check_all_tampers(answer=answer, hits=hits, check=check)
            if isinstance(check_result, FaithfulnessChecked)
            else {}
        )
        is_correct = (
            said_no_answer
            if not question.is_answerable
            else any(is_relevant(c.hit, question.evidence) for c in citations)
            and not said_no_answer
        )
        print(f"{question.id} 完成", file=sys.stderr)
        return LlmResult(
            question=question,
            answer=answer,
            is_correct=is_correct,
            evidence_in_context=any(is_relevant(hit, question.evidence) for hit in hits),
            check=check_result,
            claims=claims,
            grade_error=grade_error,
            tampers=tampers,
        )

    # 重試完仍失敗（多半是當天的免費額度用完）就停下來，把跑完的部分寫出去，報告裡會寫明題數
    results: list[LlmResult] = []
    for question in questions:
        try:
            results.append(run(question))
        except LlmError as error:
            print(f"{question.id} 重試後仍失敗，停在這裡：{error}", file=sys.stderr)
            break
    return results


def _flagged(result: LlmResult) -> int | None:
    """線上檢查標成沒依據的句數；沒檢查或檢查失敗是 None。"""
    match result.check:
        case FaithfulnessChecked(report=report):
            return len(report.unsupported)
        case _:
            return None


def _unsupported_claims(result: LlmResult) -> int | None:
    return None if result.claims is None else sum(not c.is_supported for c in result.claims)


def llm_section(results: Sequence[LlmResult], *, model: str, check_seconds: Sequence[float]) -> str:
    categories = list(dict.fromkeys(r.question.category for r in results))

    def rate(category: str) -> str:
        subset = [r.is_correct for r in results if r.question.category == category]
        return f"| {category} | {sum(subset)}/{len(subset)} |"

    def grade_row(label: str, subset: Sequence[LlmResult]) -> str:
        answered = [r for r in subset if r.check is not None]
        graded = [r for r in answered if r.claims is not None]
        claims = [c for r in graded for c in r.claims]
        score = faithfulness_score(claims)
        with_unsupported = sum(_unsupported_claims(r) > 0 for r in graded)
        return (
            f"| {label} | {len(answered)} | {len(graded)} | {len(claims)} | "
            f"{'—' if score is None else percent(score)} | {with_unsupported} |"
        )

    checked = [r for r in results if isinstance(r.check, FaithfulnessChecked)]
    failed = [r for r in results if isinstance(r.check, FaithfulnessFailed)]
    sentences = sum(len(r.check.report.sentences) for r in checked)
    flagged_sentences = sum(_flagged(r) for r in checked)
    usages = [r.check.usage for r in checked]
    known_inputs = [u.input_tokens for u in usages if u.input_tokens is not None]
    known_outputs = [u.output_tokens for u in usages if u.output_tokens is not None]

    # 回答層級：線上檢查有沒有標記 × 評分者有沒有找到沒依據的陳述
    both = [r for r in checked if r.claims is not None]

    def agree(*, flagged: bool, grader: bool) -> int:
        return sum(
            (_flagged(r) > 0) == flagged and (_unsupported_claims(r) > 0) == grader for r in both
        )

    missed = [r for r in results if r.question.is_answerable and not r.evidence_in_context]
    attempted = {
        target.label: [r.tampers[target.label] for r in results if target.label in r.tampers]
        for target in TAMPER_TARGETS
    }

    def miss_row(r: LlmResult) -> str:
        refused = NO_ANSWER in r.answer
        flagged = _flagged(r)
        unsupported = _unsupported_claims(r)
        return (
            f"| {r.question.id} | {r.question.question} | {'拒答' if refused else '作答'} | "
            f"{'—' if flagged is None else flagged} | "
            f"{'—' if unsupported is None else unsupported} | "
            f"{r.answer.strip().replace(chr(10), ' ')[:80]} |"
        )

    def detail(r: LlmResult) -> str:
        check = (
            "—"
            if r.check is None
            else "失敗"
            if isinstance(r.check, FaithfulnessFailed)
            else f"{_flagged(r)}/{len(r.check.report.sentences)}"
        )
        grade = (
            "—"
            if r.check is None
            else "失敗"
            if r.claims is None
            else f"{sum(c.is_supported for c in r.claims)}/{len(r.claims)}"
        )
        return (
            f"| {r.question.id} | {'✅' if r.is_correct else '❌'} | {check} | {grade} | "
            f"{r.answer.strip().replace(chr(10), ' ')[:80]} |"
        )

    def average(values: Sequence[int]) -> str:
        return f"{mean(values):.0f}" if values else "—"

    return "\n".join(
        [
            f"## 端到端回答（混合搜尋＋{model}）",
            "",
            "可回答題：有回答、且引用到答案切塊才算對；無答案題：回「文件中沒有相關資訊」才算對。",
            "",
            "| 類別 | 正確 |",
            "|---|---:|",
            *(rate(category) for category in categories),
            "",
            "## 回答忠實度（LLM 評分者）",
            "",
            "評分者看交給回答模型的全部片段與回答，把回答拆成事實陳述，"
            "逐一判定 supported／unsupported"
            "（prompt 是 `domain/evaluation.py` 的 `GRADER_SYSTEM_PROMPT`）。拒答不評分。"
            f"評分者與回答模型都是 `{model}`。",
            "",
            "| 類別 | 有作答 | 評分成功 | 陳述數 | 有依據的陳述 | 有任何無依據陳述的回答 |",
            "|---|---:|---:|---:|---:|---:|",
            grade_row("全部", results),
            *(grade_row(c, [r for r in results if r.question.category == c]) for c in categories),
            "",
            "## 線上逐句檢查",
            "",
            "回答送完後，`/ask` 會再呼叫一次 LLM，檢查每句是否被它引用的片段支持"
            "（`domain/faithfulness.py` 的 `FAITHFULNESS_SYSTEM_PROMPT`）。",
            "",
            "| 項目 | 數字 |",
            "|---|---:|",
            f"| 檢查的回答 | {len(checked) + len(failed)} |",
            f"| 檢查失敗（LLM 錯誤或格式不對） | {len(failed)} |",
            f"| 檢查的句子 | {sentences} |",
            f"| 標成沒有依據的句子 | {flagged_sentences} |",
            f"| 有標記的回答 | {sum(_flagged(r) > 0 for r in checked)} |",
            "| 每次檢查的耗時（秒，平均／最慢） | "
            + (f"{mean(check_seconds):.1f}／{max(check_seconds):.1f}" if check_seconds else "—")
            + " |",
            "| 每次檢查的 token（輸入／輸出，平均） | "
            f"{average(known_inputs)}／{average(known_outputs)} |",
            "",
            "跟評分者比（回答層級，兩邊都有結果的回答）：",
            "",
            "| | 評分者：有無依據的陳述 | 評分者：全部有依據 |",
            "|---|---:|---:|",
            f"| 線上檢查：有標記 | {agree(flagged=True, grader=True)} | "
            f"{agree(flagged=True, grader=False)} |",
            f"| 線上檢查：沒標記 | {agree(flagged=False, grader=True)} | "
            f"{agree(flagged=False, grader=False)} |",
            "",
            *tamper_section(attempted, note=""),
            "## 檢索沒撈到答案切塊的題目",
            "",
            "可回答題裡，答案切塊沒有進到 prompt 的題目。這時正確的行為是拒答。",
            "",
            *(
                [
                    "| 題號 | 問題 | 模型 | 線上檢查標記的句數 | 評分者：無依據陳述 "
                    "| 回答（前 80 字） |",
                    "|---|---|---|---:|---:|---|",
                    *(miss_row(r) for r in missed),
                ]
                if missed
                else ["沒有這樣的題目。"]
            ),
            "",
            "## 每一題",
            "",
            "線上檢查：標記句數／句數；評分：有依據的陳述／陳述數。",
            "",
            "| 題號 | 結果 | 線上檢查 | 評分 | 回答（前 80 字） |",
            "|---|---|---:|---:|---|",
            *(detail(r) for r in results),
        ]
    )


@dataclass(frozen=True)
class FollowUpResult:
    followup: FollowUp
    rewritten: str
    # 策略名稱 → 答案切塊的名次（沒進前 RANK_DEPTH 名是 None）
    ranks: dict[str, int | None]
    in_context: dict[str, bool]


def run_followups(
    *, conn: psycopg.Connection, followups: Sequence[FollowUp], embed: Callable, pacer: Pacer
) -> list[FollowUpResult]:
    """比較三種拿去檢索的問題：追問原句、之前的問題接上追問、LLM 改寫後的問題。"""
    settings = get_settings()
    rewrite = paced(build_rewriter(settings), pacer=pacer)

    def rewritten(followup: FollowUp) -> str:
        message = build_rewrite_message(history=followup.history, question=followup.question)
        text = "".join(item for item in rewrite(message) if isinstance(item, str))
        return parse_rewritten(text, fallback=followup.question)

    def run(followup: FollowUp) -> FollowUpResult:
        standalone = rewritten(followup)
        queries = dict(
            zip(
                FOLLOWUP_STRATEGIES,
                (followup.question, concatenated_question(followup), standalone),
                strict=True,
            )
        )
        ranked = {
            name: retrieve_hybrid(
                conn=conn,
                question=query,
                embedding=embed([query])[0],
                role=EVALUATION_ROLE,
                limit=RANK_DEPTH,
            )
            for name, query in queries.items()
        }
        context = {
            name: relevant_hits(hits, min_score=settings.min_relevance_score)[
                : settings.retrieval_top_k
            ]
            for name, hits in ranked.items()
        }
        return FollowUpResult(
            followup=followup,
            rewritten=standalone,
            ranks={
                name: first_relevant_rank(hits, followup.evidence) for name, hits in ranked.items()
            },
            in_context={
                name: any(is_relevant(hit, followup.evidence) for hit in hits)
                for name, hits in context.items()
            },
        )

    return [run(f) for f in followups]


def followup_section(results: Sequence[FollowUpResult], *, model: str) -> str:
    def row(name: str, category: str | None) -> str:
        subset = [r for r in results if category in (None, r.followup.category)]
        ranks = [r.ranks[name] for r in subset]
        in_context = sum(r.in_context[name] for r in subset)
        return (
            f"| {name} | {percent(recall_at_k(ranks, k=1))} | {percent(recall_at_k(ranks, k=3))} | "
            f"{mean_reciprocal_rank(ranks):.3f} | {in_context}/{len(subset)} |"
        )

    def table(category: str | None) -> list[str]:
        return [
            "| 拿去檢索的問題 | Recall@1 | Recall@3 | MRR | 答案切塊進入 prompt |",
            "|---|---:|---:|---:|---:|",
            *(row(name, category) for name in FOLLOWUP_STRATEGIES),
        ]

    categories = list(dict.fromkeys(r.followup.category for r in results))
    counts = "、".join(
        f"{c} {sum(r.followup.category == c for r in results)} 組" for c in categories
    )
    details = [
        f"| {r.followup.id} | {r.followup.question} | {r.rewritten} | "
        + " | ".join(str(r.ranks[name] or "—") for name in FOLLOWUP_STRATEGIES)
        + " |"
        for r in results
    ]
    return "\n".join(
        [
            FOLLOWUP_HEADING,
            "",
            "由 `scripts/evaluate.py --followups` 產生。"
            f"題庫 `eval/followups.toml` 共 {len(results)} 組對話"
            f"（{counts}），改寫用 `{model}`；檢索都是混合搜尋，沒有開重排序。",
            "",
            "### 全部",
            "",
            *table(None),
            "",
            *(
                line
                for category in categories
                for line in (f"### {category}", "", *table(category), "")
            ),
            "### 每一題",
            "",
            "| 題號 | 追問 | 改寫後 | "
            + " | ".join(f"{n}名次" for n in FOLLOWUP_STRATEGIES)
            + " |",
            "|---|---|---|" + "---:|" * len(FOLLOWUP_STRATEGIES),
            *details,
            "",
        ]
    )


def replace_section(*, report: str, heading: str, section: str) -> str:
    """把報告裡從 heading 到下一個同層標題（## ）之前的那一節換掉；沒有這一節就接在最後。"""
    start = report.find(f"\n{heading}\n")
    if start == -1:
        return f"{report.rstrip()}\n\n{section}"
    following = report.find("\n## ", start + len(heading) + 2)
    rest = "" if following == -1 else report[following:]
    return f"{report[: start + 1]}{section.rstrip()}\n{rest}"


def write_report(*, path: Path, lines: Sequence[str]) -> None:
    report = "\n".join(lines)
    path.write_text(report, encoding="utf-8", newline="\n")
    print(report)
    print(f"已寫入 {os.path.realpath(path)}", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--tamper",
        action="store_true",
        help="只重跑竄改測試（重新回答、竄改、檢查），更新 eval/llm_results.md 的那一節",
    )
    parser.add_argument(
        "--followups",
        action="store_true",
        help="只評估多輪追問的檢索（用 LLM 改寫追問），更新 eval/results.md 的最後一節",
    )
    parser.add_argument(
        "--rpm",
        type=int,
        default=DEFAULT_REQUESTS_PER_MINUTE,
        help=f"每分鐘最多呼叫幾次 LLM（預設 {DEFAULT_REQUESTS_PER_MINUTE}）",
    )
    parser.add_argument(
        "--llm",
        action="store_true",
        help="不比較檢索策略，改成用 LLM 實際回答每一題（Claude 會產生 API 費用）",
    )
    args = parser.parse_args()

    settings = get_settings()
    questions = parse_questions(tomllib.loads(QUESTIONS_FILE.read_text(encoding="utf-8")))
    embed = partial(embedding.embed_texts, model_name=settings.embedding_model)

    with db.connect(settings.database_url) as conn:
        corpus = ingest_corpus(
            conn=conn, embed=lambda t: embed(texts=t), max_chars=DEFAULT_MAX_CHARS
        )
        conn.commit()
        visible = document_store.list_documents(conn=conn, role=EVALUATION_ROLE)
        others = {d.filename for d in visible} - {p.name for p in corpus}
        if others:
            print(
                f"注意：資料庫裡還有預設資料以外的文件，會影響評估結果：{sorted(others)}",
                file=sys.stderr,
            )
        chunk_count = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        pacer = Pacer(args.rpm)

        if args.followups:
            followups = parse_followups(tomllib.loads(FOLLOWUPS_FILE.read_text(encoding="utf-8")))
            section = followup_section(
                run_followups(
                    conn=conn, followups=followups, embed=lambda t: embed(texts=t), pacer=pacer
                ),
                model=model_name(settings),
            )
            existing = RESULTS_FILE.read_text(encoding="utf-8")
            write_report(
                path=RESULTS_FILE,
                lines=[replace_section(report=existing, heading=FOLLOWUP_HEADING, section=section)],
            )
            return

        if args.tamper:
            results, completed = run_tamper(
                conn=conn, questions=questions, embed=lambda t: embed(texts=t), pacer=pacer
            )
            note = (
                f"這一節由 `scripts/evaluate.py --tamper` 單獨重跑，回答與檢查都用 "
                f"`{model_name(settings)}`；回答是重新產生的，跟上面幾節不是同一批回答，"
                "上面幾節的模型若不同，數字也不能直接比較。"
                f"這次跑完題庫 {len(questions)} 題中的 {completed} 題"
                + ("。" if completed == len(questions) else "（LLM 重試後仍失敗而停止）。")
            )
            existing = LLM_RESULTS_FILE.read_text(encoding="utf-8")
            section = "\n".join(tamper_section(results, note=note))
            write_report(
                path=LLM_RESULTS_FILE,
                lines=[replace_section(report=existing, heading=TAMPER_HEADING, section=section)],
            )
            return

        if args.llm:
            check_seconds: list[float] = []
            llm_results = run_llm(
                conn=conn,
                questions=questions,
                embed=lambda t: embed(texts=t),
                pacer=pacer,
                check_seconds=check_seconds,
            )
            write_report(
                path=LLM_RESULTS_FILE,
                lines=[
                    "# 端到端回答評估結果",
                    "",
                    "由 `scripts/evaluate.py --llm` 產生。"
                    f"題庫 `eval/questions.toml` 共 {len(questions)} 題，"
                    f"這次跑完 {len(llm_results)} 題；"
                    f"文件 {len(corpus)} 份、{chunk_count} 個切塊，沒有開重排序。",
                    "",
                    llm_section(
                        llm_results, model=model_name(settings), check_seconds=check_seconds
                    ),
                    "",
                ],
            )
            return

        embeddings = embed(texts=[q.question for q in questions])
        results = {
            name: evaluate_strategy(
                conn=conn, retrieve=retrieve, questions=questions, embeddings=embeddings
            )
            for name, retrieve in STRATEGIES.items()
        }
        chunking = chunking_table(
            conn=conn, embed=lambda t: embed(texts=t), questions=questions, embeddings=embeddings
        )

    categories = list(dict.fromkeys(q.category for q in questions))
    counts = {c: sum(q.category == c for q in questions) for c in categories}
    write_report(
        path=RESULTS_FILE,
        lines=[
            "# 檢索品質評估結果",
            "",
            f"由 `scripts/evaluate.py` 產生。題庫 `eval/questions.toml` 共 {len(questions)} 題："
            + "、".join(f"{c} {n} 題" for c, n in counts.items())
            + "。",
            f"文件：`samples/` 與 `library/` 共 {len(corpus)} 份、{chunk_count} 個切塊。"
            f"設定：embedding `{settings.embedding_model}`、top_k {settings.retrieval_top_k}、"
            f"相似度門檻 {settings.min_relevance_score}；"
            f"重排序是把混合搜尋的前 {CANDIDATES} 名交給 cross-encoder 重新排序，全部在 CPU 上跑。",
            "",
            "## 檢索命中率（可回答的題目）",
            "",
            "### 全部",
            "",
            retrieval_table(results, category=None),
            "",
            *(
                line
                for category in categories
                if any(q.is_answerable for q in questions if q.category == category)
                for line in (f"### {category}", "", retrieval_table(results, category=category), "")
            ),
            "## 檢索花的時間",
            "",
            "不含把問題向量化的時間（各策略都一樣）。",
            "",
            latency_table(results),
            "",
            "## 第 1 名的分數分不分得出有沒有答案",
            "",
            "前兩種策略的分數是向量相似度，重排序的是 cross-encoder 分數。",
            "",
            separation_table(results),
            "",
            "## 門檻篩選",
            "",
            gate_table(results),
            "",
            "## 答案切塊沒排第 1 名的題目",
            "",
            misses_table(results),
            "",
            "## 切塊大小（混合搜尋）",
            "",
            chunking,
            "",
        ],
    )


if __name__ == "__main__":
    main()
