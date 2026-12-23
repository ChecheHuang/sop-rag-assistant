"""助理模式的評估：看它有沒有叫對工具、有沒有不該開單卻開單。全部是純函式。"""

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
    # 這一題結束後應該多出幾張維修單
    orders_created: int = 0


@dataclass(frozen=True)
class AgentRun:
    tools_called: tuple[str, ...]
    answer: str
    orders_created: int


def parse_agent_cases(data: Mapping[str, object]) -> list[AgentCase]:
    return [
        AgentCase(
            id=item["id"],
            category=item["category"],
            question=item["question"],
            expected_tools=tuple(item.get("expected_tools", ())),
            forbidden_tools=tuple(item.get("forbidden_tools", ())),
            answer_contains=tuple(item.get("answer_contains", ())),
            orders_created=item.get("orders_created", 0),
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
            f"應該建立 {case.orders_created} 張維修單，實際 {run.orders_created} 張"
            if run.orders_created != case.orders_created
            else None
        ),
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
