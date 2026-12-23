import pytest

from sop_rag.domain.retrieval import (
    Hit,
    extract_terms,
    reciprocal_rank_fusion,
    relevant_hits,
    rerank_by_scores,
)


def hit(chunk_id, *, score=0.8, matched_terms=0):
    return Hit(
        chunk_id=chunk_id,
        document_id=1,
        filename="a.md",
        content="內容",
        source={},
        score=score,
        matched_terms=matched_terms,
    )


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("PN-2002-B 的檢驗標準？", ["PN-2002-B"]),
        ("CNC-A01 和 CNC-A02 多久保養", ["CNC-A01", "CNC-A02"]),
        ("QF-15 是 MRB 用的嗎", ["QF-15", "MRB"]),
        ("油壓 4.5 MPa 正常嗎", []),  # 純數字、大小寫混合的單位都不算
        ("每 500 小時保養", []),
        ("不良品要在多久內隔離？", []),
        ("PN-2002-B 和 PN-2002-B", ["PN-2002-B"]),
    ],
)
def test_extract_terms_keeps_codes_and_acronyms(question, expected):
    assert extract_terms(question) == expected


def test_rrf_ranks_items_found_by_both_lists_first():
    vector = [hit(1), hit(2), hit(3)]
    keyword = [hit(3, matched_terms=1), hit(4, matched_terms=1)]

    fused = reciprocal_rank_fusion([vector, keyword])

    assert [h.chunk_id for h in fused] == [3, 1, 2, 4]


def test_rrf_keeps_keyword_match_info_when_merging():
    fused = reciprocal_rank_fusion([[hit(1)], [hit(1, matched_terms=2)]])

    assert fused[0].matched_terms == 2


def test_rrf_of_single_list_keeps_its_order():
    assert [h.chunk_id for h in reciprocal_rank_fusion([[hit(5), hit(2)]])] == [5, 2]


def test_relevant_hits_keeps_low_score_hits_that_matched_a_code():
    hits = [hit(1, score=0.7), hit(2, score=0.3, matched_terms=1), hit(3, score=0.49)]

    assert [h.chunk_id for h in relevant_hits(hits, min_score=0.5)] == [1, 2]


def test_rerank_by_scores_orders_by_score_and_records_it():
    first, second, third = (hit(chunk_id=i) for i in (1, 2, 3))

    reranked = rerank_by_scores(hits=[first, second, third], scores=[0.2, 0.9, 0.2])

    assert [h.chunk_id for h in reranked] == [2, 1, 3]
    assert [h.rerank_score for h in reranked] == [0.9, 0.2, 0.2]
    assert first.rerank_score is None


def test_rerank_by_scores_requires_one_score_per_hit():
    with pytest.raises(ValueError):
        rerank_by_scores(hits=[hit(chunk_id=1)], scores=[])
