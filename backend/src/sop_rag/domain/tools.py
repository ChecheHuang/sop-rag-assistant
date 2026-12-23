"""助理可以呼叫的工具：規格是資料，/agent 與 MCP server 共用同一份。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sop_rag.domain.aoi_reports import GROUP_BY_LABELS, MAX_RANGE_DAYS
from sop_rag.domain.auth import CREATE_WORK_ORDERS, User, can
from sop_rag.domain.work_orders import PRIORITY_LABELS, STATUS_FILTER_LABELS

SEARCH_DOCUMENTS = "search_documents"
FIND_WORK_ORDERS = "find_work_orders"
CREATE_WORK_ORDER = "create_work_order"
GET_YIELD_REPORT = "get_yield_report"
GET_DEFECT_DISTRIBUTION = "get_defect_distribution"

MAX_QUERY_LENGTH = 500


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: Mapping[str, object]


@dataclass(frozen=True)
class ToolCall:
    # 供應商給的呼叫編號，回傳結果時要對上；Gemini 可能不給，這時是空字串
    id: str
    name: str
    arguments: Mapping[str, object]


@dataclass(frozen=True)
class ToolOutcome:
    call: ToolCall
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class TokenUsage:
    """一次 LLM 呼叫用掉的 token；供應商沒給就是 None，不自己估算。"""

    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class ModelTurn:
    """模型講完一輪：要呼叫哪些工具（空的代表回答完了），以及要接回對話紀錄的原始訊息。"""

    tool_calls: tuple[ToolCall, ...]
    # 各家 SDK 自己的訊息格式，原樣放回對話紀錄（Claude 的 thinking、Gemini 的 thought signature
    # 都在裡面，少了下一輪會被拒絕），所以這一層不解讀它
    message: object
    usage: TokenUsage = TokenUsage()


def _labels(labels: Mapping[str, str]) -> str:
    return "、".join(f"{value}（{label}）" for value, label in labels.items())


TOOL_SPECS = (
    ToolSpec(
        name=SEARCH_DOCUMENTS,
        description=(
            "搜尋公司內部 SOP 文件，回傳相關的文件片段與片段編號。"
            "凡是規定、流程、標準、週期、表單、聯絡窗口這類問題，回答前都要先用它查。"
            "料號、表單代碼、機台編號請原樣放進 query，會做精確比對。"
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "要查的問題或關鍵字，用正體中文"}
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=FIND_WORK_ORDERS,
        description=(
            "查詢設備維修單（MF-11）的現況。三個條件都可省略，省略時回傳最近的維修單。"
            "維修單的單號、狀態只能來自這個工具的結果。"
        ),
        input_schema={
            "type": "object",
            "properties": {
                "order_no": {"type": "string", "description": "維修單號，例如 WO-00012"},
                "machine_id": {"type": "string", "description": "機台編號，例如 CNC-A01"},
                "status": {
                    "type": "string",
                    "enum": list(STATUS_FILTER_LABELS),
                    "description": _labels(STATUS_FILTER_LABELS)
                    + "；問「還沒處理完」「未結案」時用 unresolved",
                },
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=CREATE_WORK_ORDER,
        description=(
            "開一張設備維修單（MF-11）。只有使用者明確要求開單時才呼叫；"
            "使用者只是問怎麼處理時不要呼叫。同一台機台已有未結案的維修單時會被拒絕。"
        ),
        input_schema={
            "type": "object",
            "properties": {
                "machine_id": {"type": "string", "description": "機台編號，例如 CNC-A01"},
                "description": {"type": "string", "description": "異常狀況，照使用者的描述寫"},
                "priority": {
                    "type": "string",
                    "enum": list(PRIORITY_LABELS),
                    "description": _labels(PRIORITY_LABELS) + "；使用者沒說緊急就用 normal",
                },
            },
            "required": ["machine_id", "description"],
            "additionalProperties": False,
        },
    ),
)

_REPORT_SCOPE = {
    "start_date": {"type": "string", "description": "開始日期（含），YYYY-MM-DD，台灣日期"},
    "end_date": {
        "type": "string",
        "description": f"結束日期（含），YYYY-MM-DD；整個區間最多 {MAX_RANGE_DAYS} 天",
    },
    "machine": {"type": "string", "description": "只看一台時填，例如 AOI-01；省略代表所有機台"},
}

# 有接 AOI 系統時才提供的工具
AOI_TOOL_SPECS = (
    ToolSpec(
        name=GET_YIELD_REPORT,
        description=(
            "查 AOI（自動光學檢測）的良率報表：實際良率、AOI 良率、誤判率與片數。"
            "比較哪一台表現好壞時用 group_by=machine，看每天的變化時用 group_by=day。"
        ),
        input_schema={
            "type": "object",
            "properties": {
                **_REPORT_SCOPE,
                "group_by": {
                    "type": "string",
                    "enum": list(GROUP_BY_LABELS),
                    "description": _labels(GROUP_BY_LABELS),
                },
            },
            "required": ["start_date", "end_date", "group_by"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=GET_DEFECT_DISTRIBUTION,
        description=(
            "查 AOI（自動光學檢測）抓到的缺陷種類分布（刮傷、異物、色不均、壞點、其他），"
            "由多到少。問哪種不良最多時用它。"
        ),
        input_schema={
            "type": "object",
            "properties": _REPORT_SCOPE,
            "required": ["start_date", "end_date"],
            "additionalProperties": False,
        },
    ),
)

# 需要權限才能用的工具；沒列到的所有登入者都能用。
# AOI 報表不列：只能讀、內容是彙總數字，現場同仁也需要看，跟查維修單同一個等級
REQUIRED_PERMISSION = {CREATE_WORK_ORDER: CREATE_WORK_ORDERS}


def tools_for(*, user: User, specs: Sequence[ToolSpec]) -> tuple[ToolSpec, ...]:
    """這個使用者可以用的工具。沒有權限的工具連規格都不給模型：模型不知道有這個工具，就不會去呼叫。"""
    return tuple(
        spec
        for spec in specs
        if spec.name not in REQUIRED_PERMISSION or can(user, REQUIRED_PERMISSION[spec.name])
    )
