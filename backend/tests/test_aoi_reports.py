from datetime import date

import pytest

from sop_rag.config import Settings
from sop_rag.domain.aoi_reports import (
    DefectCount,
    DefectQuery,
    InvalidReportQueryError,
    YieldQuery,
    YieldRow,
    defect_query,
    describe_calendar,
    describe_defects,
    describe_yield,
    yield_query,
)
from sop_rag.domain.tools import AOI_TOOL_SPECS, TOOL_SPECS
from sop_rag.services.aoi_reports import build_aoi_reports
from sop_rag.services.tools import available_specs

VALID = {"start_date": "2026-12-01", "end_date": "2026-12-31", "group_by": "machine"}


def test_valid_arguments_become_a_query_and_machine_is_normalized():
    assert yield_query(**VALID, machine=" aoi-02 ") == YieldQuery(
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 31),
        group_by="machine",
        machine="AOI-02",
    )
    assert defect_query(start_date="2026-12-01", end_date="2026-12-01").machine is None


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"start_date": "2026/12/01"}, "start_date 格式"),
        ({"start_date": "20261201"}, "start_date 格式"),
        ({"end_date": None}, "end_date 格式"),
        ({"end_date": "2026-12-32"}, "end_date 不是存在的日期"),
        ({"start_date": "2027-01-01"}, "不能晚於"),
        # 11-30～12-31 含頭含尾是 32 天
        ({"start_date": "2026-11-30"}, "最多查 31 天"),
        ({"group_by": "week"}, "group_by 只能是"),
        ({"group_by": ["day"]}, "group_by 只能是"),
        ({"machine": "CNC-A01"}, "machine 格式"),
        ({"machine": 1}, "machine 格式"),
    ],
)
def test_invalid_arguments_are_rejected(changes, message):
    with pytest.raises(InvalidReportQueryError, match=message):
        yield_query(**{**VALID, **changes})


def test_yield_report_shows_percentages_and_the_definition():
    row = YieldRow(
        group="AOI-03",
        total=200,
        pending=1,
        confirmed_defect=3,
        false_call=16,
        aoi_yield=0.9,
        actual_yield=0.98,
        false_call_rate=0.8421,
    )
    unreviewed = YieldRow(
        group="AOI-04",
        total=10,
        pending=2,
        confirmed_defect=0,
        false_call=0,
        aoi_yield=0.8,
        actual_yield=0.8,
        false_call_rate=None,
    )

    text = describe_yield(query=yield_query(**VALID), rows=[row, unreviewed])

    assert "2026-12-01 到 2026-12-31｜所有機台" in text
    assert "實際良率＝（AOI 判 OK＋複判為誤判）÷ 總片數" in text
    assert "AOI-03：實際良率 98.00%，AOI 良率 90.00%，誤判率 84.21%，總片數 200" in text
    assert "誤判率 尚無複判" in text


def test_defects_show_share_and_unknown_types_keep_their_code():
    query = DefectQuery(start_date=date(2026, 12, 7), end_date=date(2026, 12, 13), machine="AOI-02")
    counts = [
        DefectCount(defect_type="Particle", count=3),
        DefectCount(defect_type="Bubble", count=1),
    ]

    text = describe_defects(query=query, counts=counts)

    assert "AOI-02｜共 4 片" in text
    assert "異物（Particle）：3 片，占 75.00%" in text
    assert "Bubble（Bubble）：1 片，占 25.00%" in text


@pytest.mark.parametrize(
    ("today", "weekday", "last_week"),
    [
        (date(2026, 12, 14), "星期一", "2026-12-07 到 2026-12-13"),
        (date(2026, 12, 20), "星期日", "2026-12-07 到 2026-12-13"),
        (date(2027, 1, 1), "星期五", "2026-12-21 到 2026-12-27"),
    ],
)
def test_calendar_starts_weeks_on_monday(today, weekday, last_week):
    text = describe_calendar(today)

    assert weekday in text and f"上週是 {last_week}" in text


def test_report_tools_appear_only_when_aoi_is_configured():
    without = build_aoi_reports(Settings(_env_file=None, aoi_base_url=""))
    connected = build_aoi_reports(Settings(_env_file=None, aoi_base_url="http://aoi.test"))

    assert without is None and available_specs(without) == TOOL_SPECS
    assert available_specs(connected) == (*TOOL_SPECS, *AOI_TOOL_SPECS)
