import tomllib
from pathlib import Path

import pytest

from sop_rag.domain.chunking import chunk_sections
from sop_rag.domain.evaluation import (
    Evidence,
    concatenated_question,
    first_relevant_rank,
    mean_reciprocal_rank,
    parse_followups,
    parse_questions,
    recall_at_k,
)
from sop_rag.domain.retrieval import Hit
from sop_rag.parsers import parse_document
from sop_rag.services.seeding import seed_files

ROOT = Path(__file__).parents[2]


def hit(content, *, filename="a.md"):
    return Hit(chunk_id=0, document_id=0, filename=filename, content=content, source={}, score=0.0)


def test_first_relevant_rank_needs_same_file_and_text():
    evidence = [Evidence(filename="a.md", text="答案")]
    hits = [hit("無關"), hit("答案在這", filename="b.md"), hit("這裡有答案")]

    assert first_relevant_rank(hits, evidence) == 3
    assert first_relevant_rank(hits[:2], evidence) is None


def test_recall_at_k_counts_questions_found_within_k():
    ranks = [1, 2, 4, None]

    assert recall_at_k(ranks, k=1) == 0.25
    assert recall_at_k(ranks, k=3) == 0.5
    assert recall_at_k([], k=3) == 0.0


def test_mrr_averages_reciprocal_ranks_with_misses_as_zero():
    assert mean_reciprocal_rank([1, 2, None, 4]) == pytest.approx((1 + 0.5 + 0 + 0.25) / 4)


def sample_chunks() -> dict[str, list[str]]:
    return {
        path.name: [
            c.content
            for c in chunk_sections(parse_document(filename=path.name, data=path.read_bytes()))
        ]
        for path in seed_files([ROOT / "samples", ROOT / "library"])
    }


def test_question_bank_evidence_exists_in_sample_chunks():
    """每個 evidence 都要出現在預設資料切出來的某個切塊裡，避免改了文件或切塊規則卻忘了改題庫。"""
    questions = parse_questions(
        tomllib.loads((ROOT / "eval" / "questions.toml").read_text(encoding="utf-8"))
    )
    chunks_by_file = sample_chunks()
    missing = [
        (q.id, e.text)
        for q in questions
        for e in q.evidence
        if not any(e.text in content for content in chunks_by_file.get(e.filename, []))
    ]

    assert missing == []
    assert len({q.id for q in questions}) == len(questions)
    assert sum(q.is_answerable for q in questions) > 0
    assert sum(not q.is_answerable for q in questions) > 0


def test_followup_bank_evidence_exists_and_every_item_has_history():
    followups = parse_followups(
        tomllib.loads((ROOT / "eval" / "followups.toml").read_text(encoding="utf-8"))
    )
    chunks_by_file = sample_chunks()
    missing = [
        (f.id, e.text)
        for f in followups
        for e in f.evidence
        if not any(e.text in content for content in chunks_by_file.get(e.filename, []))
    ]

    assert missing == []
    assert len({f.id for f in followups}) == len(followups)
    assert all(f.history and f.evidence for f in followups)


def test_concatenated_question_puts_earlier_questions_first():
    (followup,) = parse_followups(
        {
            "followups": [
                {
                    "id": "f",
                    "category": "追問",
                    "question": "那 B 呢？",
                    "evidence": [{"file": "a.md", "text": "B"}],
                    "history": [{"question": "A 是什麼？", "answer": "A 是 [1]。"}],
                }
            ]
        }
    )

    assert concatenated_question(followup) == "A 是什麼？ 那 B 呢？"
