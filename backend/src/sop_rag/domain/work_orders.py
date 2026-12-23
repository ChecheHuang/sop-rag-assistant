"""設備維修單（MF-11）的型別與驗證規則。全部是純函式。

工具的引數來自模型，型別與內容都不能相信，所以在建立值的那一刻就驗證；
通過驗證的值才會進到資料庫那一層。
"""

import re
from dataclasses import dataclass
from datetime import datetime

PRIORITY_LABELS = {"normal": "一般", "urgent": "緊急"}
STATUS_LABELS = {"open": "待處理", "in_progress": "處理中", "done": "已完成"}
UNRESOLVED_STATUSES = ("open", "in_progress")

MACHINE_ID_PATTERN = re.compile(r"[A-Z]{2,5}-[A-Z0-9]{2,5}")
ORDER_NO_PATTERN = re.compile(r"WO-\d{5}")
MIN_DESCRIPTION_LENGTH = 5
MAX_DESCRIPTION_LENGTH = 500


class InvalidWorkOrderError(ValueError):
    """引數不合規則；訊息會回給模型，讓它修正後重試或轉告使用者。"""


@dataclass(frozen=True)
class WorkOrder:
    order_no: str
    machine_id: str
    description: str
    priority: str
    status: str
    created_at: datetime


@dataclass(frozen=True)
class NewWorkOrder:
    machine_id: str
    description: str
    priority: str


@dataclass(frozen=True)
class WorkOrderFilter:
    order_no: str | None = None
    machine_id: str | None = None
    status: str | None = None


def new_work_order(
    *, machine_id: object, description: object, priority: object = "normal"
) -> NewWorkOrder:
    text = description.strip() if isinstance(description, str) else ""
    if not MIN_DESCRIPTION_LENGTH <= len(text) <= MAX_DESCRIPTION_LENGTH:
        raise InvalidWorkOrderError(
            f"description 須為 {MIN_DESCRIPTION_LENGTH}～{MAX_DESCRIPTION_LENGTH} 字的異常描述"
        )
    return NewWorkOrder(
        machine_id=_machine_id(machine_id),
        description=text,
        priority=_one_of(priority, allowed=PRIORITY_LABELS, field="priority"),
    )


def work_order_filter(
    *, order_no: object = None, machine_id: object = None, status: object = None
) -> WorkOrderFilter:
    return WorkOrderFilter(
        order_no=None if order_no is None else _order_no(order_no),
        machine_id=None if machine_id is None else _machine_id(machine_id),
        status=None if status is None else _one_of(status, allowed=STATUS_LABELS, field="status"),
    )


def describe_work_order(order: WorkOrder) -> str:
    return (
        f"{order.order_no}｜機台 {order.machine_id}｜{STATUS_LABELS[order.status]}"
        f"｜{PRIORITY_LABELS[order.priority]}｜{order.created_at:%Y-%m-%d} 建立"
        f"｜{order.description}"
    )


def _machine_id(value: object) -> str:
    text = value.strip().upper() if isinstance(value, str) else ""
    if not MACHINE_ID_PATTERN.fullmatch(text):
        raise InvalidWorkOrderError("machine_id 格式不對，應該像 CNC-A01")
    return text


def _order_no(value: object) -> str:
    text = value.strip().upper() if isinstance(value, str) else ""
    if not ORDER_NO_PATTERN.fullmatch(text):
        raise InvalidWorkOrderError("order_no 格式不對，應該像 WO-00012")
    return text


def _one_of(value: object, *, allowed: dict[str, str], field: str) -> str:
    if value not in allowed:
        raise InvalidWorkOrderError(f"{field} 只能是 {'、'.join(allowed)}")
    return value
