"""重排序的編排：不載入真的模型，用假的評分函式。"""

from sop_rag.adapters import reranker
from sop_rag.config import Settings
from sop_rag.domain.retrieval import Hit
from sop_rag.services import retrieval
from sop_rag.services.retrieval import build_reranker, find_relevant_hits, keep_order


def hit(chunk_id, content):
    return Hit(
        chunk_id=chunk_id, document_id=1, filename="a.md", content=content, source={}, score=0.6
    )


HITS = [hit(1, "停車場位置"), hit(2, "潤滑油每 500 小時更換"), hit(3, "員工餐廳")]


def test_without_a_model_the_order_is_kept():
    rerank = build_reranker(Settings(_env_file=None, reranker_model=""))

    assert rerank is keep_order
    assert rerank(question="潤滑油多久換？", hits=HITS) == HITS


def test_with_a_model_hits_are_reordered_by_its_scores(monkeypatch):
    calls = []

    def fake_scores(*, model_name, question, passages):
        calls.append((model_name, question, list(passages)))
        return [0.9 if "潤滑油" in passage else 0.1 for passage in passages]

    monkeypatch.setattr(reranker, "score_passages", fake_scores)
    rerank = build_reranker(Settings(_env_file=None, reranker_model="假模型"))

    reranked = rerank(question="潤滑油多久換？", hits=HITS)

    assert [h.chunk_id for h in reranked] == [2, 1, 3]
    assert calls == [("假模型", "潤滑油多久換？", [h.content for h in HITS])]


def test_irrelevant_candidates_are_dropped_before_reranking_takes_the_top_k(monkeypatch):
    """重排序把不相關的切塊排到前面時，它不該佔掉名額之後才被門檻丟掉。"""
    scored = lambda chunk_id, score: Hit(  # noqa: E731
        chunk_id=chunk_id, document_id=1, filename="a.md", content="", source={}, score=score
    )
    monkeypatch.setattr(
        retrieval, "retrieve_hybrid", lambda **_: [scored(1, 0.9), scored(2, 0.3), scored(3, 0.8)]
    )
    below_threshold_first = lambda *, question, hits: sorted(hits, key=lambda h: h.score)  # noqa: E731

    hits = find_relevant_hits(
        conn=None,
        question="問題",
        embed=lambda texts: [[0.0]],
        rerank=below_threshold_first,
        role="staff",
        top_k=2,
        min_score=0.5,
    )

    assert [h.chunk_id for h in hits] == [3, 1]
