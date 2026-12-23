"""檢索結果的合併與篩選規則。全部是純函式。"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import reduce

# RRF 的平滑常數；60 是原始論文（Cormack et al., 2009）的建議值，讓排名前段的差距不會過度放大
RRF_K = 60

# 料號、表單代碼、機台編號這類「英數混合」的詞，例如 PN-2002-B、QF-15、CNC-A01
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+(?:[-_./][A-Za-z0-9]+)*")


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    document_id: int
    filename: str
    content: str
    source: Mapping[str, object]
    # 向量的 cosine 相似度（-1～1，越大越相關）
    score: float
    # 切塊裡出現了幾個問題中的代碼（關鍵字搜尋才會填）
    matched_terms: int = 0
    # 重排序模型給的相關分數（0～1）；沒有重排序時是 None
    rerank_score: float | None = None


def extract_terms(question: str) -> list[str]:
    """抽出值得精確比對的詞：英數混合（PN-2002-B）或全大寫縮寫（MRB、AQL）。

    純數字（500）太常見、一般英文單字比對不出意義，都不算。
    """
    return list(
        dict.fromkeys(
            token
            for token in TOKEN_PATTERN.findall(question)
            if _has_letter_and_digit(token)
            or (token.isalpha() and token.isupper() and len(token) >= 2)
        )
    )


def reciprocal_rank_fusion(rankings: Sequence[Sequence[Hit]], *, k: int = RRF_K) -> list[Hit]:
    """依各排名的 1 / (k + 名次) 加總合併。

    向量分數與關鍵字分數的尺度不同、不能直接相加，RRF 只看名次，所以不用調權重。
    """

    def add(scores: dict[int, tuple[float, Hit]], ranked: tuple[int, Hit]):
        rank, hit = ranked
        total, previous = scores.get(hit.chunk_id, (0.0, hit))
        merged = replace(previous, matched_terms=max(previous.matched_terms, hit.matched_terms))
        return {**scores, hit.chunk_id: (total + 1 / (k + rank), merged)}

    ranked_hits = [(rank, hit) for ranking in rankings for rank, hit in enumerate(ranking, start=1)]
    fused = reduce(add, ranked_hits, {})
    return [hit for _, hit in sorted(fused.values(), key=lambda pair: pair[0], reverse=True)]


def rerank_by_scores(*, hits: Sequence[Hit], scores: Sequence[float]) -> list[Hit]:
    """依重排序模型的分數由高到低重新排列；同分時維持原本的先後。"""
    scored = [replace(hit, rerank_score=score) for hit, score in zip(hits, scores, strict=True)]
    return sorted(scored, key=lambda hit: hit.rerank_score, reverse=True)


def relevant_hits(hits: Sequence[Hit], *, min_score: float) -> list[Hit]:
    """向量相似度夠高，或精確比對到問題裡的代碼，才交給模型。

    與其讓模型拿不相關的段落硬湊答案，不如直接回「找不到」；但料號這類代碼在向量空間裡
    彼此很像、分數常常不高，精確比對到就代表文件確實提到它。
    """
    return [hit for hit in hits if hit.score >= min_score or hit.matched_terms > 0]


def _has_letter_and_digit(token: str) -> bool:
    return any(c.isalpha() for c in token) and any(c.isdigit() for c in token)
