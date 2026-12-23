"""真的載入 bge-m3（第一次會下載約 2GB）；-m "not model" 可略過。"""

import math

import pytest

from sop_rag.adapters.embedding import EMBEDDING_DIMENSIONS, embed_texts
from sop_rag.config import get_settings

pytestmark = pytest.mark.model


def cosine(a, b):
    # 向量已正規化，內積即 cosine
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_embeddings_are_normalized_1024_dimensions():
    vectors = embed_texts(model_name=get_settings().embedding_model, texts=["機台保養", "料號"])

    assert [len(v) for v in vectors] == [EMBEDDING_DIMENSIONS] * 2
    assert all(math.isclose(math.hypot(*v), 1.0, abs_tol=1e-3) for v in vectors)


def test_related_texts_are_closer_than_unrelated():
    question, related, unrelated = embed_texts(
        model_name=get_settings().embedding_model,
        texts=[
            "CNC 車床多久要換一次潤滑油？",
            "CNC 車床每 500 小時更換潤滑油",
            "員工餐廳的營業時間",
        ],
    )

    assert cosine(question, related) > cosine(question, unrelated)


def test_empty_input_skips_model():
    assert embed_texts(model_name="不會被載入", texts=[]) == []
