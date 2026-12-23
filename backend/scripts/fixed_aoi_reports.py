"""評估用的假 AOI 用戶端：依 eval/aoi_reports.toml 的固定數字回答，不連真的系統。"""

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import timedelta

from sop_rag.domain.aoi_reports import DefectCount, DefectQuery, YieldQuery, YieldRow
from sop_rag.services.aoi_reports import AoiReports


def fixed_aoi_reports(periods: Sequence[Mapping]) -> AoiReports:
    # 展開成「一天一台」一格，再依查詢條件篩選與加總：模型查錯日期就會拿到別週的數字
    cells = [
        (period["first_day"] + timedelta(days=offset), machine)
        for period in periods
        for offset in range((period["last_day"] - period["first_day"]).days + 1)
        for machine in period["machines"]
    ]

    def matching(query: YieldQuery | DefectQuery) -> list[tuple]:
        return [
            (day, machine)
            for day, machine in cells
            if query.start_date <= day <= query.end_date
            and query.machine in (None, machine["code"])
        ]

    def fetch_yield(*, query: YieldQuery) -> list[YieldRow]:
        keyed = [
            (day.isoformat() if query.group_by == "day" else machine["code"], machine)
            for day, machine in matching(query)
        ]
        groups = sorted({key for key, _ in keyed})
        return [
            _summarize(group=group, machines=[m for key, m in keyed if key == group])
            for group in groups
        ]

    def fetch_defects(*, query: DefectQuery) -> list[DefectCount]:
        totals = sum((Counter(machine["defects"]) for _, machine in matching(query)), Counter())
        return [DefectCount(defect_type=name, count=n) for name, n in totals.most_common()]

    return AoiReports(fetch_yield=fetch_yield, fetch_defects=fetch_defects)


def _summarize(*, group: str, machines: Sequence[Mapping]) -> YieldRow:
    aoi_ok, confirmed, false_call, pending = (
        sum(m[field] for m in machines)
        for field in ("aoi_ok", "confirmed_defect", "false_call", "pending")
    )
    total = aoi_ok + confirmed + false_call + pending
    reviewed = confirmed + false_call
    return YieldRow(
        group=group,
        total=total,
        pending=pending,
        confirmed_defect=confirmed,
        false_call=false_call,
        aoi_yield=aoi_ok / total,
        actual_yield=(aoi_ok + false_call) / total,
        false_call_rate=false_call / reviewed if reviewed else None,
    )
