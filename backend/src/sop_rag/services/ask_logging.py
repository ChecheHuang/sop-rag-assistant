"""一邊把回答的事件往外送，一邊計時；結束時（不論成功或失敗）寫一筆問答紀錄。"""

import logging
from collections.abc import Callable, Iterator

from sop_rag.adapters import ask_logs, db
from sop_rag.adapters.llm import LlmError
from sop_rag.domain.ask_log import AskContext, AskLog, TimedEvent, build_ask_log
from sop_rag.domain.events import AnswerEvent

logger = logging.getLogger(__name__)

AskLogSaver = Callable[[AskLog], None]


def build_ask_log_saver(database_url: str) -> AskLogSaver:
    def save(log: AskLog) -> None:
        # 另開一條連線：回答用的那條可能正卡在失敗的交易裡，或使用者中斷時已經關掉
        with db.connect(database_url) as conn:
            ask_logs.insert(conn=conn, log=log)

    return save


def with_ask_log(
    *,
    events: Iterator[AnswerEvent],
    context: AskContext,
    clock: Callable[[], float],
    save: AskLogSaver,
) -> Iterator[AnswerEvent]:
    """clock 回傳秒數，只用來算差距（正式環境傳 time.monotonic）。"""
    started = clock()
    timed: list[TimedEvent] = []

    def elapsed_ms() -> int:
        return round((clock() - started) * 1000)

    def finish(error: str | None) -> None:
        log = build_ask_log(context=context, events=timed, total_ms=elapsed_ms(), error=error)
        try:
            save(log)
        # 紀錄是附帶的：寫不進去不能讓已經回答完的問答變成失敗，但要在 log 留下痕跡
        except Exception:
            logger.exception("問答紀錄寫入失敗")

    try:
        for event in events:
            timed.append(TimedEvent(at_ms=elapsed_ms(), event=event))
            yield event
    # BaseException：使用者關掉頁面時收到的是 GeneratorExit，那一題也要記
    except BaseException as error:
        finish(_error_text(error))
        raise
    finish(None)


def _error_text(error: BaseException) -> str:
    if isinstance(error, GeneratorExit):
        return "使用者在回答完成前中斷連線"
    # LlmError 的訊息本來就是給人看的；其他例外要附上型別才看得出是什麼
    return str(error) if isinstance(error, LlmError) else f"{type(error).__name__}：{error}"
