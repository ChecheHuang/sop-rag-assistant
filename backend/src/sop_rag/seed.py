"""匯入預設資料（`SEED_DIRS` 指到的資料夾）；資料庫已經有文件時什麼都不做。

uv run python -m sop_rag.seed
"""

from pathlib import Path

from sop_rag.adapters import db, embedding
from sop_rag.config import get_settings
from sop_rag.services.seeding import seed_documents


def main() -> None:
    settings = get_settings()
    directories = [Path(d.strip()) for d in settings.seed_dirs.split(",") if d.strip()]
    with db.connect(settings.database_url) as conn:
        imported = seed_documents(
            conn=conn,
            directories=directories,
            embed=lambda texts: embedding.embed_texts(
                model_name=settings.embedding_model, texts=texts
            ),
        )
    print(f"預設資料：匯入 {len(imported)} 份文件" if imported else "預設資料：略過")


if __name__ == "__main__":
    main()
