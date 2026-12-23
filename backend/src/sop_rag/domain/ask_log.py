"""問答紀錄：由一題的事件算出一筆紀錄，由多筆紀錄算出使用狀況。全部是純函式。

現在時間、經過多久都由外層傳進來，這裡不讀時鐘。
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from sop_rag.domain.events import (
    AgentToolStep,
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
from sop_rag.domain.prompting import NO_ANSWER

ASK = "ask"
AGENT = "agent"

CHECKED = "checked"
CHECK_FAILED = "failed"

ANSWERED = "answered"
NOT_FOUND = "not_found"
ERROR = "error"

# 「今天」「每日」都以台灣日期為準，伺服器（容器）的時區通常是 UTC
TAIWAN = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class AskContext:
    """開始回答之前就知道的事。"""

    asked_at: datetime
    username: str
    # 當時的角色；之後調整角色不影響舊紀錄
    role: str
    mode: str
    provider: str
    model: str
    question: str


@dataclass(frozen=True)
class TimedEvent:
    # 從開始回答起算的毫秒數
    at_ms: int
    event: AnswerEvent


@dataclass(frozen=True)
class ToolUse:
    name: str
    is_error: bool


@dataclass(frozen=True)
class FaithfulnessLog:
    """回答送完後那次忠實度檢查的結果與代價。用量跟回答本身分開記，才看得出檢查多花了多少。"""

    status: str
    # 檢查了幾句、幾句沒有依據；檢查失敗時是 None
    sentences: int | None
    unsupported: int | None
    # 從開始檢查到有結果（或失敗）的毫秒數
    ms: int
    input_tokens: int | None
    output_tokens: int | None
    error: str | None


@dataclass(frozen=True)
class AskLog:
    context: AskContext
    status: str
    error: str | None
    total_ms: int
    # 一個字都還沒回就失敗時是 None
    first_text_ms: int | None
    llm_calls: int
    tools: tuple[ToolUse, ...]
    # 供應商沒給、或有一次呼叫中途失敗時是 None：只加總拿得到的部分會讓人以為用量比較少
    input_tokens: int | None
    output_tokens: int | None
    # 有之前的對話時，追問改寫成、實際拿去檢索的問題；單輪問答與助理模式是 None
    rewritten_question: str | None = None
    # 沒有檢查（拒答、助理模式、還沒答完就失敗）是 None
    faithfulness: FaithfulnessLog | None = None


@dataclass(frozen=True)
class ToolStats:
    name: str
    calls: int
    errors: int


@dataclass(frozen=True)
class DailyCount:
    day: date
    count: int


@dataclass(frozen=True)
class UsageSummary:
    total: int
    not_found: int
    errors: int
    # 耗時只算有正常結束的：失敗的可能一開始就斷掉，混進來會讓延遲看起來變好
    p50_ms: int | None
    p95_ms: int | None
    average_input_tokens: float | None
    average_output_tokens: float | None
    tools: tuple[ToolStats, ...]
    daily: tuple[DailyCount, ...]


def build_ask_log(
    *, context: AskContext, events: Sequence[TimedEvent], total_ms: int, error: str | None
) -> AskLog:
    happened = [timed.event for timed in events]
    started = sum(isinstance(e, LlmStarted) for e in happened)
    usages = [e.usage for e in happened if isinstance(e, LlmFinished)]
    is_complete = len(usages) == started
    # 引用送出時回答已經完整送到使用者面前；之後才中斷（多半是檢查依據時使用者關掉頁面），
    # 這一題仍依內容算已回答或找不到，中斷的原因記在忠實度檢查那一欄
    is_answered = any(isinstance(e, AnswerCitations) for e in happened)
    answer_error = None if is_answered else error
    return AskLog(
        context=context,
        status=ERROR if answer_error is not None else _status(happened),
        error=answer_error,
        total_ms=total_ms,
        first_text_ms=next(
            (t.at_ms for t in events if isinstance(t.event, AnswerDelta) and t.event.text.strip()),
            None,
        ),
        llm_calls=started,
        tools=tuple(
            ToolUse(name=e.call.name, is_error=e.is_error)
            for e in happened
            if isinstance(e, AgentToolStep)
        ),
        input_tokens=_total([u.input_tokens for u in usages]) if is_complete else None,
        output_tokens=_total([u.output_tokens for u in usages]) if is_complete else None,
        rewritten_question=next(
            (e.question for e in happened if isinstance(e, QuestionRewritten)), None
        ),
        faithfulness=_faithfulness(events, total_ms=total_ms, error=error),
    )


def summarize_usage(logs: Sequence[AskLog]) -> UsageSummary:
    # 回答送出後的忠實度檢查不算：使用者等的是回答，檢查的時間另外記在 faithfulness.ms
    durations = [_answer_ms(log) for log in logs if log.status != ERROR]
    tool_uses = [tool for log in logs for tool in log.tools]
    calls = Counter(tool.name for tool in tool_uses)
    errors = Counter(tool.name for tool in tool_uses if tool.is_error)
    days = Counter(log.context.asked_at.astimezone(TAIWAN).date() for log in logs)
    return UsageSummary(
        total=len(logs),
        not_found=sum(log.status == NOT_FOUND for log in logs),
        errors=sum(log.status == ERROR for log in logs),
        p50_ms=percentile(durations, percent=50),
        p95_ms=percentile(durations, percent=95),
        average_input_tokens=_average([log.input_tokens for log in logs]),
        average_output_tokens=_average([log.output_tokens for log in logs]),
        tools=tuple(
            ToolStats(name=name, calls=count, errors=errors[name])
            for name, count in calls.most_common()
        ),
        daily=tuple(DailyCount(day=day, count=days[day]) for day in sorted(days, reverse=True)),
    )


def percentile(values: Sequence[int], *, percent: int) -> int | None:
    """最近名次法：回傳實際發生過的一個值，不做內插。資料少時 p95 就是最慢的那一筆。"""
    if not values:
        return None
    # 用整數運算無條件進位，避免浮點誤差讓名次差一
    rank = -(-percent * len(values) // 100)
    return sorted(values)[rank - 1]


def window_start(*, now: datetime, days: int) -> datetime:
    """「最近 N 天」從哪一刻起算：含今天，從台灣時間的零點開始。"""
    first_day = now.astimezone(TAIWAN).date() - timedelta(days=days - 1)
    return datetime.combine(first_day, time.min, tzinfo=TAIWAN)


def _faithfulness(
    events: Sequence[TimedEvent], *, total_ms: int, error: str | None
) -> FaithfulnessLog | None:
    started = next((t.at_ms for t in events if isinstance(t.event, FaithfulnessStarted)), None)
    if started is None:
        return None
    ended = next(
        (t for t in events if isinstance(t.event, FaithfulnessChecked | FaithfulnessFailed)), None
    )
    match ended:
        case TimedEvent(at_ms=at_ms, event=FaithfulnessChecked(report=report, usage=usage)):
            return FaithfulnessLog(
                status=CHECKED,
                sentences=len(report.sentences),
                unsupported=len(report.unsupported),
                ms=at_ms - started,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                error=None,
            )
        case TimedEvent(at_ms=at_ms, event=FaithfulnessFailed(message=message)):
            return _failed_check(ms=at_ms - started, error=message)
        case _:
            # 檢查到一半使用者就關掉頁面，或其他例外中斷了串流
            return _failed_check(
                ms=total_ms - started, error=f"檢查完成前就中斷：{error or '原因不明'}"
            )


def _failed_check(*, ms: int, error: str) -> FaithfulnessLog:
    return FaithfulnessLog(
        status=CHECK_FAILED,
        sentences=None,
        unsupported=None,
        ms=ms,
        input_tokens=None,
        output_tokens=None,
        error=error,
    )


def _answer_ms(log: AskLog) -> int:
    return log.total_ms - (log.faithfulness.ms if log.faithfulness else 0)


def _status(events: Sequence[AnswerEvent]) -> str:
    """有沒有找到答案只能從回答的內容判斷：講了固定的拒答句、又沒有引用任何片段。"""
    answer = "".join(e.text for e in events if isinstance(e, AnswerDelta))
    has_citations = any(e.citations for e in events if isinstance(e, AnswerCitations))
    # 模型有時會漏掉句號，或在後面補一句
    says_no_answer = NO_ANSWER.rstrip("。") in answer
    return NOT_FOUND if says_no_answer and not has_citations else ANSWERED


def _total(values: Sequence[int | None]) -> int | None:
    return None if None in values else sum(values)


def _average(values: Sequence[int | None]) -> float | None:
    known = [value for value in values if value is not None]
    return sum(known) / len(known) if known else None
