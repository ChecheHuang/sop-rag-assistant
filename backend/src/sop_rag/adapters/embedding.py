from collections.abc import Sequence
from functools import lru_cache

from sentence_transformers import SentenceTransformer

EMBEDDING_DIMENSIONS = 1024


@lru_cache
def _load_model(model_name: str) -> SentenceTransformer:
    # 模型約 2GB，載入要數秒；整個行程只載一次
    return SentenceTransformer(model_name, device="cpu")


def embed_texts(*, model_name: str, texts: Sequence[str]) -> list[list[float]]:
    if not texts:
        return []
    # 正規化後 cosine 距離等同內積，對應資料表的 vector_cosine_ops 索引
    vectors = _load_model(model_name).encode(list(texts), normalize_embeddings=True, batch_size=16)
    return vectors.tolist()
