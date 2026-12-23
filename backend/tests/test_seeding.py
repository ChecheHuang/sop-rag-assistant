import pytest

from sop_rag.adapters import db
from sop_rag.adapters.embedding import EMBEDDING_DIMENSIONS
from sop_rag.config import get_settings
from sop_rag.services.ingestion import ingest_document
from sop_rag.services.seeding import restricted_roles, seed_documents, seed_files

PREFIX = "pytest-"


def fake_embed(texts):
    return [[1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1) for _ in texts]


def test_seed_files_lists_supported_files_in_directory_then_name_order(tmp_path):
    notes, samples = tmp_path / "notes", tmp_path / "samples"
    notes.mkdir()
    samples.mkdir()
    for path in (notes / "b.md", notes / "a.MD", notes / "skip.py", samples / "c.pdf"):
        path.write_bytes(b"x")
    (notes / "folder.md").mkdir()

    files = seed_files([samples, tmp_path / "missing", notes])

    assert [f.name for f in files] == ["c.pdf", "a.MD", "b.md"]


def test_restricted_roles_come_from_access_file_and_default_to_none(tmp_path):
    assert restricted_roles(tmp_path) == {}

    (tmp_path / "access.toml").write_text('"核決.md" = ["engineer"]\n', encoding="utf-8")

    assert restricted_roles(tmp_path) == {"核決.md": ["engineer"]}


@pytest.mark.db
def test_seed_is_skipped_when_database_already_has_documents(tmp_path):
    (tmp_path / (PREFIX + "預設.md")).write_text("# 預設\n\n內容", encoding="utf-8")
    with db.connect(get_settings().database_url) as conn:
        try:
            ingest_document(
                conn=conn,
                filename=PREFIX + "既有.md",
                data="# 既有\n\n內容".encode(),
                embed=fake_embed,
            )

            imported = seed_documents(conn=conn, directories=[tmp_path], embed=fake_embed)

            names = [row[0] for row in conn.execute("SELECT filename FROM documents")]
            assert imported == []
            assert PREFIX + "預設.md" not in names
        finally:
            conn.execute("DELETE FROM documents WHERE filename LIKE %s", (PREFIX + "%",))
