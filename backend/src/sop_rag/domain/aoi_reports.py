"""AOI 檢測報表的查詢條件與呈現。全部是純函式。

查詢條件來自模型，建立時就驗證；報表整理成精簡的文字再給模型，不把對方 API 的 JSON 原樣丟回去：
比率先換算成百分比、定義寫清楚，模型就不必自己算，也不會把 AOI 良率當成實際良率。
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

GROUP_BY_LABELS = {"machine": "每台機台在整個區間的合計", "day": "每一天，所有機台合計"}
DEFECT_LABELS = {
    "Scratch": "刮傷",
    "Particle": "異物",
    "Mura": "色不均",
    "DeadPixel": "壞點",
    "Other": "其他",
}
AOI_MACHINE_PATTERN = re.compile(r"AOI-\d{2}")
# 一次最多查一個月：依日分組時一天一列，再長會把模型的上下文塞滿，也避免大範圍查詢拖慢對方系統
MAX_RANGE_DAYS = 31
WEEKDAYS = "一二三四五六日"


class InvalidReportQueryError(ValueError):
    """查詢條件不合規則；訊息會回給模型，讓它修正後重試。"""


@dataclass(frozen=True)
class YieldQuery:
    start_date: date
    end_date: date
    group_by: str
    machine: str | None = None


@dataclass(frozen=True)
class DefectQuery:
    start_date: date
    end_date: date
    machine: str | None = None


@dataclass(frozen=True)
class YieldRow:
    # 依查詢的分組方式，是日期或機台代號
    group: str
    total: int
    pending: int
    confirmed_defect: int
    false_call: int
    # 比率都是 0～1
    aoi_yield: float
    actual_yield: float
    # 還沒有任何一片複判過就沒有誤判率
    false_call_rate: float | None


@dataclass(frozen=True)
class DefectCount:
    defect_type: str
    count: int


def yield_query(
    *, start_date: object, end_date: object, group_by: object, machine: object = None
) -> YieldQuery:
    # 轉成 tuple：模型可能給陣列，陣列不能拿去查 dict 的鍵
    if group_by not in tuple(GROUP_BY_LABELS):
        raise InvalidReportQueryError(f"group_by 只能是 {'、'.join(GROUP_BY_LABELS)}")
    start, end = _date_range(start_date=start_date, end_date=end_date)
    return YieldQuery(
        start_date=start, end_date=end, group_by=group_by, machine=_optional_machine(machine)
    )


def defect_query(*, start_date: object, end_date: object, machine: object = None) -> DefectQuery:
    start, end = _date_range(start_date=start_date, end_date=end_date)
    return DefectQuery(start_date=start, end_date=end, machine=_optional_machine(machine))


def describe_yield(*, query: YieldQuery, rows: Sequence[YieldRow]) -> str:
    return "\n".join(
        [
            f"AOI 良率報表｜{_scope(query)}｜{GROUP_BY_LABELS[query.group_by]}",
            "實際良率＝（AOI 判 OK＋複判為誤判）÷ 總片數，還沒複判的 NG 先算不良；"
            "AOI 良率＝AOI 判 OK ÷ 總片數；誤判率＝誤判 ÷ 已複判的 NG。",
            *(_yield_line(row) for row in rows),
        ]
    )


def describe_defects(*, query: DefectQuery, counts: Sequence[DefectCount]) -> str:
    total = sum(c.count for c in counts)
    return "\n".join(
        [
            f"AOI 缺陷分布｜{_scope(query)}｜共 {total} 片",
            "依 AOI 機台判定的缺陷種類計數，包含之後複判為誤判的。",
            *(
                f"{DEFECT_LABELS.get(c.defect_type, c.defect_type)}（{c.defect_type}）："
                f"{c.count} 片，占 {_percent(c.count / total)}"
                for c in counts
            ),
        ]
    )


def describe_calendar(today: date) -> str:
    """今天與本週、上週的起訖日。先由程式算好：模型自己推算星期幾常常會錯一天。"""
    monday = today - timedelta(days=today.weekday())
    return (
        f"今天是 {today}（星期{WEEKDAYS[today.weekday()]}，台灣日期）；"
        f"本週從 {monday}（星期一）開始，"
        f"上週是 {monday - timedelta(days=7)} 到 {monday - timedelta(days=1)}"
    )


def _yield_line(row: YieldRow) -> str:
    false_call_rate = "尚無複判" if row.false_call_rate is None else _percent(row.false_call_rate)
    return (
        f"{row.group}：實際良率 {_percent(row.actual_yield)}，AOI 良率 {_percent(row.aoi_yield)}，"
        f"誤判率 {false_call_rate}，總片數 {row.total}"
        f"（真不良 {row.confirmed_defect}、誤判 {row.false_call}、未複判 {row.pending}）"
    )


def _scope(query: YieldQuery | DefectQuery) -> str:
    return f"{query.start_date} 到 {query.end_date}｜{query.machine or '所有機台'}"


def _percent(ratio: float) -> str:
    return f"{ratio * 100:.2f}%"


def _date_range(*, start_date: object, end_date: object) -> tuple[date, date]:
    start = _date(start_date, field="start_date")
    end = _date(end_date, field="end_date")
    if start > end:
        raise InvalidReportQueryError("start_date 不能晚於 end_date")
    # 含頭含尾，所以同一天是 1 天
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise InvalidReportQueryError(f"一次最多查 {MAX_RANGE_DAYS} 天，請縮短區間")
    return start, end


def _date(value: object, *, field: str) -> date:
    try:
        # 只收 YYYY-MM-DD；fromisoformat 也接受 20261207 這類寫法，但格式統一才好排查問題
        if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value, re.ASCII):
            return date.fromisoformat(value)
    except ValueError as error:
        raise InvalidReportQueryError(f"{field} 不是存在的日期") from error
    raise InvalidReportQueryError(f"{field} 格式不對，應該像 2026-12-07")


def _optional_machine(value: object) -> str | None:
    if value is None:
        return None
    text = value.strip().upper() if isinstance(value, str) else ""
    if not AOI_MACHINE_PATTERN.fullmatch(text):
        raise InvalidReportQueryError("machine 格式不對，應該像 AOI-01")
    return text
