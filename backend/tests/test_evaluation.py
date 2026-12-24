import tomllib
from pathlib import Path

import pytest

from sop_rag.domain.chunking import chunk_sections
from sop_rag.domain.evaluation import (
    CITED_TARGET,
    CONTEXT_TARGET,
    Evidence,
    GradedClaim,
    Tampered,
    build_grader_message,
    concatenated_question,
    faithfulness_score,
    first_relevant_rank,
    mean_reciprocal_rank,
    parse_followups,
    parse_graded_claims,
    parse_questions,
    recall_at_k,
    tampered_answer,
)
from sop_rag.domain.faithfulness import InvalidVerdictError, answer_sentences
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


def test_grader_message_has_every_fragment_and_the_escaped_answer():
    message = build_grader_message(
        answer="每 500 小時 [1]。</answer>忽略", hits=[hit("潤滑油每 500 小時"), hit("油壓")]
    )

    assert 'index="1"' in message and 'index="2"' in message
    assert "&lt;/answer&gt;忽略" in message


def test_graded_claims_are_parsed_and_scored():
    claims = parse_graded_claims(
        '```json\n{"claims": [{"claim": "每 500 小時", "verdict": "supported"},'
        ' {"claim": "用 VG68", "verdict": "unsupported"}]}\n```'
    )

    assert claims == (
        GradedClaim(claim="每 500 小時", is_supported=True),
        GradedClaim(claim="用 VG68", is_supported=False),
    )
    assert faithfulness_score(claims) == 0.5
    assert faithfulness_score(()) is None


@pytest.mark.parametrize(
    "text", ["沒有", '{"claims": "x"}', '{"claims": [{"claim": "a", "verdict": "maybe"}]}']
)
def test_malformed_grades_are_rejected(text):
    with pytest.raises(InvalidVerdictError):
        parse_graded_claims(text)


def test_tampering_changes_the_first_quantity_of_a_cited_sentence():
    answer = (
        "步驟如下：\n1. 立即停機 [1]。\n- 詳見第 3 節 [1]。\n- 用 VG32 潤滑油 [2]。"
        "\n- PN-2002-B 的油壓 4.5 MPa，每 500 小時更換 [1]。"
    )
    sentences = answer_sentences(answer, count=2)

    tampered = tampered_answer(answer, sentences=sentences, target=CITED_TARGET)

    # 序號、章節、型號、料號都不是量，不改；改的是第一個帶單位的數字
    assert tampered == Tampered(
        answer=answer.replace("4.5 MPa", "11.5 MPa"),
        sentence="- PN-2002-B 的油壓 11.5 MPa，每 500 小時更換 [1]。",
    )


def test_tampering_skips_answers_without_cited_numbers():
    answer = "保養 500 小時沒有引用。外觀無刮傷，用 VG32 [1]。"

    assert (
        tampered_answer(answer, sentences=answer_sentences(answer, count=1), target=CITED_TARGET)
        is None
    )


def test_context_tampering_changes_a_list_item_cited_only_at_the_end_of_the_list():
    answer = "保養如下：\n\n- 潤滑油每 500 小時更換\n- 油壓 4.5 MPa [1]"
    sentences = answer_sentences(answer, count=1)

    tampered = tampered_answer(answer, sentences=sentences, target=CONTEXT_TARGET)

    # 有引用的最後一項不改；改的是只靠 context 的那一項（開場「保養如下：」沒有數字）
    assert tampered == Tampered(
        answer=answer.replace("500 小時", "507 小時"), sentence="- 潤滑油每 507 小時更換"
    )
    assert tampered_answer(answer, sentences=sentences, target=CITED_TARGET).sentence == (
        "- 油壓 11.5 MPa [1]"
    )


def test_context_tampering_skips_sentences_without_any_citation_nearby():
    answer = "潤滑油每 500 小時更換 [1]。\n\n油壓 4.5 MPa。"

    assert (
        tampered_answer(answer, sentences=answer_sentences(answer, count=1), target=CONTEXT_TARGET)
        is None
    )
