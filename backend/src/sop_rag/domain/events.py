"""回答一題的過程中陸續發生的事。

問答與助理兩種模式送出同一組事件，由 API 層轉成 SSE、由問答紀錄算出耗時與用量。
"""

from dataclasses import dataclass

from sop_rag.domain.faithfulness import FaithfulnessReport
from sop_rag.domain.prompting import Citation
from sop_rag.domain.tools import TokenUsage, ToolCall
from sop_rag.domain.work_orders import NewWorkOrder


@dataclass(frozen=True)
class AnswerDelta:
    text: str


@dataclass(frozen=True)
class QuestionRewritten:
    """有之前的對話時，追問改寫成的獨立問題；檢索用的是它。"""

    question: str


@dataclass(frozen=True)
class AgentToolStep:
    call: ToolCall
    summary: str
    is_error: bool
    # 等使用者確認的維修單草稿；畫面依它顯示「確認開單」
    proposal: NewWorkOrder | None = None


@dataclass(frozen=True)
class AnswerCitations:
    citations: list[Citation]


@dataclass(frozen=True)
class FaithfulnessStarted:
    """回答送完後開始逐句檢查依據；前端據此顯示「檢查中」。"""


@dataclass(frozen=True)
class FaithfulnessChecked:
    report: FaithfulnessReport
    # 檢查這次呼叫的用量，跟回答的用量分開記
    usage: TokenUsage


@dataclass(frozen=True)
class FaithfulnessFailed:
    """檢查本身失敗（LLM 錯誤、結果格式不對）。已送出的回答不受影響，但要讓使用者知道沒檢查。"""

    message: str


@dataclass(frozen=True)
class LlmStarted:
    """開始呼叫一次 LLM。跟 LlmFinished 分開送，呼叫到一半失敗時才知道有一次的用量沒拿到。"""


@dataclass(frozen=True)
class LlmFinished:
    usage: TokenUsage


AnswerEvent = (
    AnswerDelta
    | QuestionRewritten
    | AgentToolStep
    | AnswerCitations
    | LlmStarted
    | LlmFinished
    | FaithfulnessStarted
    | FaithfulnessChecked
    | FaithfulnessFailed
)
