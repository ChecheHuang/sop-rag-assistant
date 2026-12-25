"""/health 在資料庫連不上時的行為；不需要資料庫。"""

import psycopg
from fastapi.testclient import TestClient

from sop_rag.api import main


def test_health_reports_503_when_database_unreachable(monkeypatch):
    def refuse(_: str) -> psycopg.Connection:
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(main.db, "connect", refuse)

    response = TestClient(main.app).get("/health")

    assert (response.status_code, response.json()) == (
        503,
        {"status": "error", "database": "error"},
    )
