"""呼叫 AOI 不良品追蹤系統的報表 API（唯讀）。用標準函式庫發請求，理由同 ollama.py。"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from http.client import HTTPException
from urllib import error, parse, request

from sop_rag.domain.aoi_reports import DefectCount, DefectQuery, YieldQuery, YieldRow

HTTP_UNAUTHORIZED = 401
# 報表是資料庫彙總，正常一秒內；等太久使用者只會看到助理沒反應
TIMEOUT_SECONDS = 10
# 我們的工具引數用小寫，對方的 API 用 C# 列舉的名稱
GROUP_BY_PARAMS = {"day": "Day", "machine": "Machine"}


class AoiError(RuntimeError):
    """查 AOI 系統失敗；訊息會回給模型，由它轉告使用者。"""


@dataclass(frozen=True)
class AoiConnection:
    base_url: str
    username: str
    password: str


def fetch_yield(*, connection: AoiConnection, query: YieldQuery) -> list[YieldRow]:
    rows = _get_report(
        connection=connection,
        path="/api/reports/yield",
        params={**_scope_params(query), "groupBy": GROUP_BY_PARAMS[query.group_by]},
    )
    try:
        return [
            YieldRow(
                group=row["group"],
                total=row["total"],
                pending=row["pending"],
                confirmed_defect=row["confirmedDefect"],
                false_call=row["falseCall"],
                aoi_yield=row["aoiYield"],
                actual_yield=row["actualYield"],
                false_call_rate=row["falseCallRate"],
            )
            for row in rows
        ]
    except (KeyError, TypeError) as shape_error:
        raise _unexpected_format() from shape_error


def fetch_defects(*, connection: AoiConnection, query: DefectQuery) -> list[DefectCount]:
    rows = _get_report(
        connection=connection, path="/api/reports/defects", params=_scope_params(query)
    )
    try:
        return [DefectCount(defect_type=row["defectType"], count=row["count"]) for row in rows]
    except (KeyError, TypeError) as shape_error:
        raise _unexpected_format() from shape_error


def _scope_params(query: YieldQuery | DefectQuery) -> dict[str, str]:
    dates = {"from": query.start_date.isoformat(), "to": query.end_date.isoformat()}
    return dates if query.machine is None else {**dates, "machine": query.machine}


def _get_report(
    *, connection: AoiConnection, path: str, params: Mapping[str, str]
) -> Sequence[Mapping]:
    return _send(
        request.Request(
            f"{_base_url(connection)}{path}?{parse.urlencode(params)}",
            headers=_auth_headers(connection),
        )
    )


def _auth_headers(connection: AoiConnection) -> dict[str, str]:
    """每次查詢都重新登入，不快取 token：一題頂多查幾次報表，多一個請求換掉過期與重試的處理。"""
    if not (connection.username or connection.password):
        return {}
    body = _send(
        request.Request(
            f"{_base_url(connection)}/api/auth/login",
            data=json.dumps(
                {"username": connection.username, "password": connection.password}
            ).encode(),
            headers={"Content-Type": "application/json"},
        )
    )
    try:
        return {"Authorization": f"Bearer {body['token']}"}
    except (KeyError, TypeError) as shape_error:
        raise _unexpected_format() from shape_error


def _base_url(connection: AoiConnection) -> str:
    return connection.base_url.rstrip("/")


def _send(http_request: request.Request) -> object:
    try:
        with request.urlopen(http_request, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read())
    except error.HTTPError as http_error:
        if http_error.code == HTTP_UNAUTHORIZED:
            raise AoiError(
                "AOI 系統拒絕登入，請管理員檢查 AOI_USERNAME 與 AOI_PASSWORD 設定"
            ) from http_error
        raise AoiError(
            f"AOI 系統回報錯誤（HTTP {http_error.code}）：{_problem_title(http_error)}"
        ) from http_error
    except ValueError as decode_error:
        raise _unexpected_format() from decode_error
    # OSError 涵蓋連不上（URLError）、逾時與連線中斷；HTTPException 是回應只收到一半
    except (OSError, HTTPException) as connection_error:
        raise AoiError("連不上 AOI 系統，請稍後再試") from connection_error


def _problem_title(http_error: error.HTTPError) -> str:
    """對方的錯誤是 Problem Details，title 是給人看的訊息；中間的代理伺服器回的可能不是 JSON。"""
    try:
        return str(json.loads(http_error.read())["title"])
    except (ValueError, KeyError, TypeError):
        return "沒有說明"


def _unexpected_format() -> AoiError:
    return AoiError("AOI 系統回傳的格式跟預期不同，沒有取得報表")
