"""依設定決定有沒有接 AOI 系統，組出查報表的操作。"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial

from sop_rag.adapters import aoi
from sop_rag.config import Settings
from sop_rag.domain.aoi_reports import DefectCount, YieldRow


@dataclass(frozen=True)
class AoiReports:
    fetch_yield: Callable[..., Sequence[YieldRow]]
    fetch_defects: Callable[..., Sequence[DefectCount]]


def build_aoi_reports(settings: Settings) -> AoiReports | None:
    """None 代表沒有接 AOI 系統。"""
    if not settings.aoi_base_url:
        return None
    connection = aoi.AoiConnection(
        base_url=settings.aoi_base_url,
        username=settings.aoi_username,
        password=settings.aoi_password,
    )
    return AoiReports(
        fetch_yield=partial(aoi.fetch_yield, connection=connection),
        fetch_defects=partial(aoi.fetch_defects, connection=connection),
    )
