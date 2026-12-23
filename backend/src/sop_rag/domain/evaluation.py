"""檢索品質指標：Recall@k、MRR。全部是純函式。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sop_rag.domain.conversation import HistoryTurn
from sop_rag.domain.retrieval import Hit


@dataclass(frozen=True)
class Evidence:
    """答案所在的切塊：來自這個檔案、內容包含這段文字。"""

    filename: str
    text: str


@dataclass(frozen=True)
class EvalQuestion:
    id: str
    category: str
    question: str
    evidence: tuple[Evidence, ...] = ()

    @property
    def is_answerable(self) -> bool:
        return bool(self.evidence)


def parse_questions(data: Mapping[str, object]) -> list[EvalQuestion]:
    """題庫 TOML 讀進來的 dict → EvalQuestion；evidence 沒寫就是無答案題。"""
    return [
        EvalQuestion(
            id=item["id"],
            category=item["category"],
            question=item["question"],
            evidence=tuple(
                Evidence(filename=e["file"], text=e["text"]) for e in item.get("evidence", [])
            ),
        )
        for item in data["questions"]
    ]


@dataclass(frozen=True)
class FollowUp:
    """多輪追問的一題：之前的對話＋追問，答案所在的切塊。"""

    id: str
    category: str
    history: tuple[HistoryTurn, ...]
    question: str
    evidence: tuple[Evidence, ...]


def parse_followups(data: Mapping[str, object]) -> list[FollowUp]:
    return [
        FollowUp(
            id=item["id"],
            category=item["category"],
            history=tuple(
                HistoryTurn(question=turn["question"], answer=turn["answer"])
                for turn in item["history"]
            ),
            question=item["question"],
            evidence=tuple(Evidence(filename=e["file"], text=e["text"]) for e in item["evidence"]),
        )
        for item in data["followups"]
    ]


def concatenated_question(followup: FollowUp) -> str:
    """不用 LLM 的對照組：把之前的問題跟追問接在一起拿去檢索。"""
    return " ".join([*(turn.question for turn in followup.history), followup.question])


def is_relevant(hit: Hit, evidence: Sequence[Evidence]) -> bool:
    return any(hit.filename == e.filename and e.text in hit.content for e in evidence)


def first_relevant_rank(hits: Sequence[Hit], evidence: Sequence[Evidence]) -> int | None:
    """第一個命中的名次（從 1 起算）；都沒命中回 None。"""
    return next(
        (rank for rank, hit in enumerate(hits, start=1) if is_relevant(hit, evidence)), None
    )


def recall_at_k(ranks: Sequence[int | None], *, k: int) -> float:
    """前 k 名內找到答案切塊的題目比例。每題只要找到一個答案切塊就算命中。"""
    if not ranks:
        return 0.0
    return sum(1 for rank in ranks if rank is not None and rank <= k) / len(ranks)


def mean_reciprocal_rank(ranks: Sequence[int | None]) -> float:
    """答案排第 1 名得 1 分、第 2 名 0.5 分…，沒找到 0 分，再取平均；反映答案排得多前面。"""
    if not ranks:
        return 0.0
    return sum(1 / rank for rank in ranks if rank is not None) / len(ranks)
