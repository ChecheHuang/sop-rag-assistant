"""匯入／列出／刪除文件的 API 整合測試。需要資料庫；向量化用假的，不必載入 bge-m3。"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sop_rag.adapters import db
from sop_rag.adapters.embedding import EMBEDDING_DIMENSIONS
from sop_rag.api.main import app, get_embedder
from sop_rag.config import get_settings
from sop_rag.services.seeding import ACCESS_FILE

pytestmark = pytest.mark.db

SAMPLES = Path(__file__).parents[2] / "samples"
# 測試上傳的檔名都加這個前綴，結束時只清掉這些，不動開發中手動上傳的文件
PREFIX = "pytest-"
FAKE_VECTOR = [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)


def fake_embed(texts):
    return [FAKE_VECTOR for _ in texts]


@pytest.fixture
def client(admin, headers_for):
    """預設以文件管理員的身分送請求；要換身分時在個別請求帶 headers。"""
    app.dependency_overrides[get_embedder] = lambda: fake_embed
    yield TestClient(app, headers=headers_for(admin))
    app.dependency_overrides.clear()
    with db.connect(get_settings().database_url) as conn:
        conn.execute("DELETE FROM documents WHERE filename LIKE %s", (PREFIX + "%",))


@pytest.fixture
def conn():
    with db.connect(get_settings().database_url) as connection:
        yield connection


def upload(client, *, filename, data):
    return client.post("/documents", files={"file": (filename, data)})


@pytest.mark.parametrize(
    "sample", sorted(p.name for p in SAMPLES.iterdir() if p.name != ACCESS_FILE)
)
def test_upload_sample_stores_chunks_with_vectors(client, conn, sample):
    response = upload(client, filename=PREFIX + sample, data=(SAMPLES / sample).read_bytes())

    assert response.status_code == 201
    body = response.json()
    assert body["chunk_count"] > 0
    rows = conn.execute(
        "SELECT chunk_index, source, vector_dims(embedding) FROM chunks"
        " WHERE document_id = %s ORDER BY chunk_index",
        (body["id"],),
    ).fetchall()
    assert [index for index, _, _ in rows] == list(range(body["chunk_count"]))
    assert all(source for _, source, _ in rows)
    assert {dims for _, _, dims in rows} == {EMBEDDING_DIMENSIONS}


def test_reupload_same_filename_replaces_old_version(client, conn):
    filename = PREFIX + "改版.md"
    first = upload(client, filename=filename, data="# 舊版\n\n舊的內容".encode()).json()
    second = upload(client, filename=filename, data="# 新版\n\n新的內容".encode()).json()

    assert second["id"] != first["id"]
    contents = conn.execute(
        "SELECT c.content FROM chunks c JOIN documents d ON d.id = c.document_id"
        " WHERE d.filename = %s",
        (filename,),
    ).fetchall()
    assert contents == [("新版\n新的內容",)]


def test_list_documents_includes_uploaded(client):
    uploaded = upload(client, filename=PREFIX + "清單.md", data="內容".encode()).json()

    listed = client.get("/documents").json()

    assert uploaded in listed


def test_only_document_managers_may_upload_or_delete(client, staff, engineer, headers_for):
    uploaded = upload(client, filename=PREFIX + "權限.md", data="內容".encode()).json()

    for user in (staff, engineer):
        headers = headers_for(user)
        refused_upload = client.post(
            "/documents", files={"file": (PREFIX + "偷傳.md", b"x")}, headers=headers
        )
        refused_delete = client.delete(f"/documents/{uploaded['id']}", headers=headers)
        assert (refused_upload.status_code, refused_delete.status_code) == (403, 403)
    assert "沒有上傳與刪除文件的權限" in refused_upload.json()["detail"]


def test_restricted_document_is_listed_only_for_allowed_roles(client, staff, engineer, headers_for):
    restricted = client.post(
        "/documents",
        files={"file": (PREFIX + "限定.md", "內容".encode())},
        data={"allowed_roles": ["engineer"]},
    ).json()

    # 文件管理員一定看得到，否則沒有人能刪或改版
    assert restricted["allowed_roles"] == ["engineer", "admin"]
    names_for = lambda user: {  # noqa: E731
        d["filename"] for d in client.get("/documents", headers=headers_for(user)).json()
    }
    assert PREFIX + "限定.md" not in names_for(staff)
    assert PREFIX + "限定.md" in names_for(engineer)


def test_unknown_role_in_audience_is_rejected(client):
    response = client.post(
        "/documents",
        files={"file": (PREFIX + "限定.md", "內容".encode())},
        data={"allowed_roles": ["boss"]},
    )

    assert response.status_code == 422 and "boss" in response.json()["detail"]


def test_delete_document_removes_it_and_its_chunks(client, conn):
    uploaded = upload(client, filename=PREFIX + "刪除.md", data="內容".encode()).json()

    assert client.delete(f"/documents/{uploaded['id']}").status_code == 204
    assert client.delete(f"/documents/{uploaded['id']}").status_code == 404
    (remaining,) = conn.execute(
        "SELECT count(*) FROM chunks WHERE document_id = %s", (uploaded["id"],)
    ).fetchone()
    assert remaining == 0


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        (PREFIX + "簡報.pptx", b"anything"),  # 不支援的格式
        (PREFIX + "空白.md", b"  \n\n "),  # 沒有文字
        (PREFIX + "壞檔.pdf", b"not a pdf"),  # 壞檔
    ],
)
def test_invalid_upload_is_rejected_with_422(client, filename, data):
    response = upload(client, filename=filename, data=data)

    assert response.status_code == 422
    assert response.json()["detail"]


def test_upload_over_size_limit_is_rejected_with_413(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_upload_bytes", 10)

    response = upload(client, filename=PREFIX + "太大.md", data=b"x" * 11)

    assert response.status_code == 413


def test_reupload_without_audience_keeps_the_restriction(client, staff, headers_for):
    """改版時忘了再選一次限閱對象，限閱文件不能因此變成所有人可看。"""

    def upload(data):
        return client.post(
            "/documents", files={"file": (PREFIX + "限定.md", "新版內容".encode())}, data=data
        ).json()

    upload({"allowed_roles": ["engineer"]})

    assert upload({})["allowed_roles"] == ["engineer", "admin"]
    visible_to_staff = {
        d["filename"] for d in client.get("/documents", headers=headers_for(staff)).json()
    }
    assert PREFIX + "限定.md" not in visible_to_staff
    # 明確指定時照指定的改
    assert upload({"allowed_roles": ["admin"]})["allowed_roles"] == ["admin"]
