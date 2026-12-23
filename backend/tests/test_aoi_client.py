"""AOI 用戶端：對本機起的假伺服器發請求，不碰真的網路（做法同 test_ollama.py）。"""

import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qsl, urlsplit

import pytest

from sop_rag.adapters import aoi
from sop_rag.domain.aoi_reports import DefectCount, DefectQuery, YieldQuery, YieldRow

DATES = {"start_date": date(2026, 12, 7), "end_date": date(2026, 12, 13)}
YIELD_QUERY = YieldQuery(**DATES, group_by="machine", machine="AOI-02")
DEFECT_QUERY = DefectQuery(**DATES)
YIELD_JSON = {
    "group": "AOI-02",
    "total": 200,
    "aoiOk": 184,
    "aoiNg": 16,
    "pending": 1,
    "confirmedDefect": 13,
    "falseCall": 2,
    "aoiYield": 0.92,
    "actualYield": 0.93,
    "falseCallRate": None,
}


@pytest.fixture
def fake_server():
    """依「方法 路徑」回劇本裡的 (狀態碼, 內容)，並記下收到的請求。"""
    state = {"responses": {}, "requests": []}

    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            url = urlsplit(self.path)
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            state["requests"].append(
                {
                    "path": url.path,
                    "params": dict(parse_qsl(url.query)),
                    "authorization": self.headers.get("Authorization"),
                    "body": json.loads(body) if body else None,
                }
            )
            status, content = state["responses"][url.path]
            self.send_response(status)
            self.end_headers()
            self.wfile.write(
                content if isinstance(content, bytes) else json.dumps(content).encode()
            )

        do_GET = do_POST = respond

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["base_url"] = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()


def connection(server, *, username="", password=""):
    return aoi.AoiConnection(
        base_url=server["base_url"] + "/", username=username, password=password
    )


def test_without_account_calls_the_report_directly(fake_server):
    fake_server["responses"] = {"/api/reports/yield": (200, [YIELD_JSON])}

    rows = aoi.fetch_yield(connection=connection(fake_server), query=YIELD_QUERY)

    assert rows == [
        YieldRow(
            group="AOI-02",
            total=200,
            pending=1,
            confirmed_defect=13,
            false_call=2,
            aoi_yield=0.92,
            actual_yield=0.93,
            false_call_rate=None,
        )
    ]
    (sent,) = fake_server["requests"]
    assert sent["params"] == {
        "from": "2026-12-07",
        "to": "2026-12-13",
        "groupBy": "Machine",
        "machine": "AOI-02",
    }
    assert sent["authorization"] is None


def test_with_account_logs_in_first_and_sends_the_token(fake_server):
    fake_server["responses"] = {
        "/api/auth/login": (200, {"token": "t0ken"}),
        "/api/reports/defects": (200, [{"defectType": "Particle", "count": 3}]),
    }

    counts = aoi.fetch_defects(
        connection=connection(fake_server, username="viewer", password="demo-viewer"),
        query=DEFECT_QUERY,
    )

    assert counts == [DefectCount(defect_type="Particle", count=3)]
    login, report = fake_server["requests"]
    assert login["body"] == {"username": "viewer", "password": "demo-viewer"}
    assert report["authorization"] == "Bearer t0ken"
    assert report["params"] == {"from": "2026-12-07", "to": "2026-12-13"}


@pytest.mark.parametrize(
    ("status", "content", "message"),
    [
        (400, {"title": "日期區間不正確"}, "HTTP 400）：日期區間不正確"),
        (502, b"<html>bad gateway</html>", "HTTP 502）：沒有說明"),
        (401, {"title": "未登入"}, "AOI_USERNAME"),
        (200, b"<html>login page</html>", "格式跟預期不同"),
        (200, [{"kind": "Particle"}], "格式跟預期不同"),
    ],
)
def test_bad_responses_become_readable_errors(fake_server, status, content, message):
    fake_server["responses"] = {"/api/reports/defects": (status, content)}

    with pytest.raises(aoi.AoiError, match=message):
        aoi.fetch_defects(connection=connection(fake_server), query=DEFECT_QUERY)


def test_unreachable_server_raises_readable_error():
    # 埠 9 是 discard，本機沒有服務在聽
    nowhere = aoi.AoiConnection(base_url="http://127.0.0.1:9", username="", password="")

    with pytest.raises(aoi.AoiError, match="連不上 AOI 系統"):
        aoi.fetch_yield(connection=nowhere, query=YIELD_QUERY)
