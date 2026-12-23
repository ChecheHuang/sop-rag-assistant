"""本機的重排序模型（cross-encoder）：把問題和一個切塊一起讀，直接判斷相關程度。"""

from collections.abc import Sequence
from functools import lru_cache

from sentence_transformers import CrossEncoder

# 超過的部分截掉；切塊上限 500 字加上問題，512 個 token 大致夠用
MAX_TOKENS = 512


@lru_cache
def _load_model(model_name: str) -> CrossEncoder:
    # 模型 1～2GB，載入要數秒；整個行程只載一次
    return CrossEncoder(model_name, device="cpu", max_length=MAX_TOKENS)


def score_passages(*, model_name: str, question: str, passages: Sequence[str]) -> list[float]:
    """每個切塊跟問題的相關分數（0～1，越大越相關），順序與 passages 相同。"""
    if not passages:
        return []
    pairs = [(question, passage) for passage in passages]
    return _load_model(model_name).predict(pairs, batch_size=len(pairs)).tolist()
