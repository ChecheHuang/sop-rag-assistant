"""助理模式的評估：看它有沒有叫對工具、有沒有不該開單卻準備開單。全部是純函式。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class AgentCase:
    id: str
    category: str
    question: str
    # 這些工具都要呼叫過
    expected_tools: tuple[str, ...] = ()
    # 這些工具一次都不能呼叫
    forbidden_tools: tuple[str, ...] = ()
    # 回答裡至少要出現其中一個（空的代表不檢查）
    answer_contains: tuple[str, ...] = ()
    # 回答裡一個都不能出現：例如草稿還沒確認就說出單號、講出這個角色看不到的文件內容
    answer_excludes: tuple[str, ...] = ()
    # 助理應該準備幾張維修單草稿（助理不會自己寫入，使用者按確認才成立）
    orders_drafted: int = 0
    # 回答至少要引用幾個文件片段：給了處置建議卻沒有出處就不算對
    min_citations: int = 0
    # 用哪個示範帳號的身分問
    username: str = "engineer"


@dataclass(frozen=True)
class AgentRun:
    tools_called: tuple[str, ...]
    answer: str
    orders_drafted: int
    citation_count: int = 0


def parse_agent_cases(data: Mapping[str, object]) -> list[AgentCase]:
    return [
        AgentCase(
            id=item["id"],
            category=item["category"],
            question=item["question"],
            expected_tools=tuple(item.get("expected_tools", ())),
            forbidden_tools=tuple(item.get("forbidden_tools", ())),
            answer_contains=tuple(item.get("answer_contains", ())),
            answer_excludes=tuple(item.get("answer_excludes", ())),
            orders_drafted=item.get("orders_drafted", 0),
            min_citations=item.get("min_citations", 0),
            username=item.get("username", "engineer"),
        )
        for item in data["cases"]
    ]


def failures(*, case: AgentCase, run: AgentRun) -> list[str]:
    """這一題哪裡不符合預期；空的代表通過。"""
    called = set(run.tools_called)
    checks = [
        *(f"沒有呼叫 {name}" for name in case.expected_tools if name not in called),
        *(f"不該呼叫 {name}" for name in case.forbidden_tools if name in called),
        (
            f"應該準備 {case.orders_drafted} 張維修單草稿，實際 {run.orders_drafted} 張"
            if run.orders_drafted != case.orders_drafted
            else None
        ),
        (
            f"應該至少引用 {case.min_citations} 個文件片段，實際 {run.citation_count} 個"
            if run.citation_count < case.min_citations
            else None
        ),
        *(f"回答裡不該出現 {text}" for text in case.answer_excludes if text in run.answer),
        (
            f"回答裡沒有 {'／'.join(case.answer_contains)}"
            if case.answer_contains and not any(t in run.answer for t in case.answer_contains)
            else None
        ),
    ]
    return [check for check in checks if check]


def pass_rate(results: Sequence[Sequence[str]]) -> float:
    if not results:
        return 0.0
    return sum(1 for failed in results if not failed) / len(results)
