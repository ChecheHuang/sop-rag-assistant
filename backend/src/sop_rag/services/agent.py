"""助理模式：模型自己決定要查文件、查維修單還是開單，可以連續呼叫好幾次工具再回答。"""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date

from sop_rag.adapters.llm import LlmError
from sop_rag.config import Settings
from sop_rag.domain.auth import User
from sop_rag.domain.conversation import HistoryTurn, agent_question, recent_history
from sop_rag.domain.events import (
    AgentToolStep,
    AnswerCitations,
    AnswerDelta,
    AnswerEvent,
    LlmFinished,
    LlmStarted,
)
from sop_rag.domain.prompting import agent_system_prompt, citations_for
from sop_rag.domain.retrieval import Hit
from sop_rag.domain.tools import ModelTurn, ToolOutcome, ToolSpec, tools_for
from sop_rag.services.generation import PROVIDERS
from sop_rag.services.tools import ToolExecutor

# 一題最多讓模型講幾輪。正常情況 2～4 輪就結束；設上限是避免模型卡在重複呼叫工具時無限燒錢
MAX_TURNS = 6


@dataclass(frozen=True)
class AgentChat:
    """一家 LLM 的對話操作；對話紀錄的格式各家不同，由 adapter 自己保管。"""

    start: Callable[[str], list]
    stream_turn: Callable[[Sequence], Iterator[str | ModelTurn]]
    extend: Callable[..., list]


def build_agent_chat(
    *, settings: Settings, user: User, specs: Sequence[ToolSpec], today: date
) -> AgentChat:
    # 多輪對話加工具呼叫時各家的訊息格式不同，
    # 每家 adapter 各有一組 start_chat／stream_turn／extend_chat
    adapter, connection_of = PROVIDERS[settings.llm_provider]
    tools = tools_for(user=user, specs=specs)
    system = agent_system_prompt(user=user, tools=tools, today=today)
    return AgentChat(
        start=adapter.start_chat,
        stream_turn=lambda history: adapter.stream_turn(
            **connection_of(settings),
            system=system,
            tools=tools,
            history=history,
        ),
        extend=adapter.extend_chat,
    )


def run_agent(
    *,
    question: str,
    history: Sequence[HistoryTurn] = (),
    chat: AgentChat,
    execute: ToolExecutor,
    max_turns: int = MAX_TURNS,
) -> Iterator[AnswerEvent]:
    # 之前的對話只用文字帶進第一則訊息：上一輪的工具呼叫與結果不重放，規定要它重新查
    messages = chat.start(agent_question(history=recent_history(history), question=question))
    hits: Sequence[Hit] = []
    answer: list[str] = []
    for _ in range(max_turns):
        turn = None
        yield LlmStarted()
        for item in chat.stream_turn(messages):
            if isinstance(item, ModelTurn):
                turn = item
            else:
                answer.append(item)
                yield AnswerDelta(item)
        if turn is None:
            raise LlmError("模型沒有回應，請再試一次")
        yield LlmFinished(turn.usage)
        if not turn.tool_calls:
            yield AnswerCitations(citations_for(answer="".join(answer), hits=hits))
            return
        outcomes = []
        for call in turn.tool_calls:
            result = execute(call=call, hits=hits)
            hits = result.hits
            outcomes.append(
                ToolOutcome(call=call, content=result.content, is_error=result.is_error)
            )
            yield AgentToolStep(
                call=call,
                summary=result.summary,
                is_error=result.is_error,
                proposal=result.proposal,
            )
        if answer and not answer[-1].endswith("\n"):
            # 模型在呼叫工具前講的話（「我先查一下」）跟後面的回答分段，不要黏在一起
            answer.append("\n\n")
            yield AnswerDelta("\n\n")
        messages = chat.extend(history=messages, turn=turn, outcomes=outcomes)
    raise LlmError(f"助理用了 {max_turns} 輪還沒完成，已停止。請把問題拆小一點再試")
