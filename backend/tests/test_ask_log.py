"""問答紀錄的純函式，以及一邊送事件一邊計時的包裝（假時鐘，不需要資料庫）。"""

from datetime import UTC, date, datetime

import pytest

from sop_rag.adapters.llm import LlmError
from sop_rag.domain.ask_log import (
    AskContext,
    AskLog,
    DailyCount,
    FaithfulnessLog,
    TimedEvent,
    ToolStats,
    ToolUse,
    build_ask_log,
    percentile,
    summarize_usage,
    window_start,
)
from sop_rag.domain.events import (
    AgentToolStep,
    AnswerCitations,
    AnswerDelta,
    FaithfulnessChecked,
    FaithfulnessFailed,
    FaithfulnessStarted,
    LlmFinished,
    LlmStarted,
)
from sop_rag.domain.faithfulness import FaithfulnessReport, Sentence
from sop_rag.domain.prompting import NO_ANSWER, Citation
from sop_rag.domain.retrieval import Hit
from sop_rag.domain.tools import TokenUsage, ToolCall
from sop_rag.services.ask_logging import with_ask_log

CONTEXT = AskContext(
    asked_at=datetime(2026, 12, 16, 3, tzinfo=UTC),
    username="engineer",
    role="engineer",
    mode="agent",
    provider="gemini",
    model="g-test",
    question="主軸異音怎麼辦？",
)
CITATION = Citation(
    number=1,
    hit=Hit(chunk_id=1, document_id=1, filename="a.md", content="停機", source={}, score=0.9),
    location="",
)


SENTENCE = Sentence(text="應立即停機 [1]", cited=(1,))


def step(name, *, is_error=False):
    call = ToolCall(id="", name=name, arguments={})
    return AgentToolStep(call=call, summary="", is_error=is_error)


def finished(*, input_tokens, output_tokens):
    return LlmFinished(TokenUsage(input_tokens=input_tokens, output_tokens=output_tokens))


def build(*events, error=None):
    """每個事件間隔 100 毫秒。"""
    timed = [TimedEvent(at_ms=n * 100, event=event) for n, event in enumerate(events)]
    return build_ask_log(context=CONTEXT, events=timed, total_ms=2000, error=error)


def test_log_collects_first_text_tools_and_total_tokens():
    log = build(
        LlmStarted(),
        finished(input_tokens=100, output_tokens=10),
        step("search_documents"),
        step("create_work_order", is_error=True),
        # 分段用的空白不算「第一段文字」
        AnswerDelta("\n\n"),
        LlmStarted(),
        AnswerDelta("應立即停機 [1]"),
        finished(input_tokens=200, output_tokens=30),
        AnswerCitations([CITATION]),
    )

    assert log == AskLog(
        context=CONTEXT,
        status="answered",
        error=None,
        total_ms=2000,
        first_text_ms=600,
        llm_calls=2,
        tools=(
            ToolUse(name="search_documents", is_error=False),
            ToolUse(name="create_work_order", is_error=True),
        ),
        input_tokens=300,
        output_tokens=40,
    )


def test_tokens_are_unknown_when_any_call_did_not_report_them():
    interrupted = build(
        LlmStarted(), finished(input_tokens=100, output_tokens=10), LlmStarted(), error="斷線"
    )
    partly_reported = build(LlmStarted(), finished(input_tokens=100, output_tokens=None))

    assert (interrupted.llm_calls, interrupted.input_tokens, interrupted.output_tokens) == (
        2,
        None,
        None,
    )
    assert (partly_reported.input_tokens, partly_reported.output_tokens) == (100, None)


@pytest.mark.parametrize(
    ("answer", "citations", "status"),
    [
        (NO_ANSWER, [], "not_found"),
        ("文件中沒有相關資訊，建議洽詢人資室。", [], "not_found"),
        # 部分有依據、部分找不到的回答算有回答
        (f"需停機 [1]。費用的部分{NO_ANSWER}", [CITATION], "answered"),
        ("WO-00001 還在處理中。", [], "answered"),
    ],
)
def test_status_depends_on_the_refusal_sentence_and_citations(answer, citations, status):
    assert build(AnswerDelta(answer), AnswerCitations(citations)).status == status


def test_error_wins_over_the_answer_so_far():
    log = build(AnswerDelta(NO_ANSWER), error="連線中斷")

    assert (log.status, log.error) == ("error", "連線中斷")


@pytest.mark.parametrize(
    ("values", "percent", "expected"),
    [
        ([], 50, None),
        ([7], 95, 7),
        ([30, 10, 20], 50, 20),
        (list(range(1, 21)), 95, 19),
        (list(range(1, 101)), 95, 95),
    ],
)
def test_percentile_returns_an_observed_value(values, percent, expected):
    assert percentile(values, percent=percent) == expected


def log_of(*, at, status="answered", total_ms=1000, tools=(), tokens=None):
    return AskLog(
        context=AskContext(**{**vars(CONTEXT), "asked_at": at}),
        status=status,
        error=None,
        total_ms=total_ms,
        first_text_ms=None,
        llm_calls=1,
        tools=tools,
        input_tokens=tokens,
        output_tokens=tokens,
    )


def test_summary_counts_failures_tools_and_days():
    search_ok = ToolUse(name="search_documents", is_error=False)
    logs = [
        # UTC 12-15 17:00 是台灣的 12-16 凌晨
        log_of(at=datetime(2026, 12, 15, 17, tzinfo=UTC), tools=(search_ok, search_ok), tokens=100),
        log_of(
            at=datetime(2026, 12, 16, 3, tzinfo=UTC),
            total_ms=3000,
            status="not_found",
            tools=(ToolUse(name="get_yield_report", is_error=True),),
            tokens=300,
        ),
        # 失敗的不算進耗時，沒有 token 的不算進平均
        log_of(at=datetime(2026, 12, 15, 3, tzinfo=UTC), total_ms=9, status="error"),
    ]

    summary = summarize_usage(logs)

    assert (summary.total, summary.not_found, summary.errors) == (3, 1, 1)
    assert (summary.p50_ms, summary.p95_ms) == (1000, 3000)
    assert (summary.average_input_tokens, summary.average_output_tokens) == (200, 200)
    assert summary.tools == (
        ToolStats(name="search_documents", calls=2, errors=0),
        ToolStats(name="get_yield_report", calls=1, errors=1),
    )
    assert summary.daily == (
        DailyCount(day=date(2026, 12, 16), count=2),
        DailyCount(day=date(2026, 12, 15), count=1),
    )


def test_summary_of_nothing_has_no_made_up_numbers():
    summary = summarize_usage([])

    assert (summary.total, summary.p50_ms, summary.average_input_tokens) == (0, None, None)


def test_window_starts_at_midnight_in_taiwan_and_includes_today():
    # 台灣時間已經是 12-17 凌晨 1 點
    start = window_start(now=datetime(2026, 12, 16, 17, tzinfo=UTC), days=7)

    assert start.isoformat() == "2026-12-11T00:00:00+08:00"


def logged(*, events, save):
    ticks = iter(range(100))
    return with_ask_log(events=events, context=CONTEXT, clock=lambda: next(ticks), save=save)


def test_wrapper_passes_events_through_and_saves_one_log():
    saved = []
    events = [AnswerDelta("你好"), AnswerCitations([])]

    assert list(logged(events=iter(events), save=saved.append)) == events

    (log,) = saved
    # 假時鐘每看一次前進一秒：起點、兩個事件、結束
    assert (log.first_text_ms, log.total_ms, log.status) == (1000, 3000, "answered")


@pytest.mark.parametrize(
    ("raised", "message"),
    [
        (LlmError("Gemini API 超過免費額度"), "Gemini API 超過免費額度"),
        (RuntimeError("壞了"), "RuntimeError：壞了"),
    ],
)
def test_failed_answers_are_saved_and_the_error_still_propagates(raised, message):
    def failing():
        yield AnswerDelta("我先查")
        raise raised

    saved = []
    with pytest.raises(type(raised)):
        list(logged(events=failing(), save=saved.append))

    assert [(log.status, log.error) for log in saved] == [("error", message)]


def test_disconnected_user_is_saved_too():
    saved = []
    stream = logged(events=iter([AnswerDelta("你"), AnswerDelta("好")]), save=saved.append)

    next(stream)
    stream.close()

    assert [(log.status, log.error) for log in saved] == [("error", "使用者在回答完成前中斷連線")]


def test_failure_to_save_does_not_break_the_answer_but_is_logged(caplog):
    def broken_save(log):
        raise OSError("資料庫連不上")

    events = [AnswerDelta("你好")]

    assert list(logged(events=iter(events), save=broken_save)) == events
    assert "問答紀錄寫入失敗" in caplog.text and "資料庫連不上" in caplog.text


def test_faithfulness_check_time_and_usage_are_logged_apart_from_the_answer():
    report = FaithfulnessReport(sentences=(SENTENCE, SENTENCE), unsupported=(SENTENCE,))
    log = build(
        LlmStarted(),
        AnswerDelta("應立即停機 [1]"),
        finished(input_tokens=200, output_tokens=30),
        AnswerCitations([CITATION]),
        FaithfulnessStarted(),
        FaithfulnessChecked(report=report, usage=TokenUsage(input_tokens=90, output_tokens=7)),
    )

    assert log.faithfulness == FaithfulnessLog(
        status="checked",
        sentences=2,
        unsupported=1,
        ms=100,
        input_tokens=90,
        output_tokens=7,
        error=None,
    )
    assert (log.status, log.llm_calls, log.input_tokens) == ("answered", 1, 200)


def test_failed_check_is_logged_on_the_check_and_the_question_stays_answered():
    failed = build(
        AnswerDelta("應立即停機 [1]"),
        AnswerCitations([CITATION]),
        FaithfulnessStarted(),
        FaithfulnessFailed("HTTP 503"),
    )

    assert (failed.status, failed.error) == ("answered", None)
    assert (failed.faithfulness.status, failed.faithfulness.error) == ("failed", "HTTP 503")
    assert failed.faithfulness.ms == 100
    assert build(AnswerDelta(NO_ANSWER), AnswerCitations([])).faithfulness is None


def test_disconnect_during_the_check_does_not_turn_the_answer_into_an_error():
    interrupted = build(
        AnswerDelta("應立即停機 [1]"),
        AnswerCitations([CITATION]),
        FaithfulnessStarted(),
        error="使用者在回答完成前中斷連線",
    )

    assert (interrupted.status, interrupted.error) == ("answered", None)
    assert interrupted.faithfulness.status == "failed"
    assert "使用者在回答完成前中斷連線" in interrupted.faithfulness.error
    assert interrupted.faithfulness.ms == 2000 - 200


def test_disconnect_before_citations_is_still_an_error():
    log = build(AnswerDelta("應立即"), error="使用者在回答完成前中斷連線")

    assert (log.status, log.error) == ("error", "使用者在回答完成前中斷連線")


def test_latency_percentiles_leave_out_the_faithfulness_check():
    checked = build(
        AnswerDelta("應立即停機 [1]"),
        AnswerCitations([CITATION]),
        FaithfulnessStarted(),
        FaithfulnessFailed("HTTP 503"),
    )

    summary = summarize_usage([checked])

    # total_ms 2000，檢查從第 200 毫秒到第 300 毫秒
    assert (summary.p50_ms, summary.p95_ms) == (1900, 1900)
