"""呼叫 Claude 產生回答（串流）。"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache

import anthropic

from sop_rag.adapters.llm import LlmError, LlmRateLimitError
from sop_rag.domain.tools import ModelTurn, TokenUsage, ToolCall, ToolOutcome, ToolSpec

MAX_TOKENS = 8000


@lru_cache
def _client(api_key: str | None) -> anthropic.Anthropic:
    # api_key 為 None 時，SDK 會自己從 ANTHROPIC_API_KEY 等環境變數找憑證
    return anthropic.Anthropic(api_key=api_key)


def stream_answer(
    *,
    api_key: str | None,
    model: str,
    system: str,
    user_message: str,
    max_tokens: int = MAX_TOKENS,
) -> Iterator[str | TokenUsage]:
    """max_tokens 到了就停，已經寫出的文字照樣送出（改寫追問只用第一行，截斷不影響）。"""
    client = _ready_client(api_key)
    with (
        _translated_errors(),
        client.messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user_message}],
            # 依片段回答不需要深度推理，low 讓回應更快、更省 token
            output_config={"effort": "low"},
        ) as stream,
    ):
        yield from stream.text_stream
        message = stream.get_final_message()
        if message.stop_reason == "refusal":
            raise LlmError("模型拒絕回答這個問題")
        yield _usage(message)


def start_chat(question: str) -> list[dict]:
    return [{"role": "user", "content": question}]


def stream_turn(
    *, api_key: str | None, model: str, system: str, tools: Sequence[ToolSpec], history: Sequence
) -> Iterator[str | ModelTurn]:
    """助理模式的一輪：逐段送出文字，最後送出這一輪要呼叫的工具。"""
    client = _ready_client(api_key)
    with (
        _translated_errors(),
        client.messages.stream(
            model=model,
            max_tokens=MAX_TOKENS,
            system=system,
            tools=[
                {"name": t.name, "description": t.description, "input_schema": dict(t.input_schema)}
                for t in tools
            ],
            messages=list(history),
            output_config={"effort": "low"},
        ) as stream,
    ):
        yield from stream.text_stream
        message = stream.get_final_message()
    if message.stop_reason == "refusal":
        raise LlmError("模型拒絕回答這個問題")
    # max_tokens 等其他原因停下來時，tool_use 的引數可能只寫到一半，不能執行
    if message.stop_reason not in ("end_turn", "tool_use"):
        raise LlmError(f"模型沒有正常結束（{message.stop_reason}），請再試一次")
    calls = (
        tuple(
            ToolCall(id=block.id, name=block.name, arguments=block.input)
            for block in message.content
            if block.type == "tool_use"
        )
        if message.stop_reason == "tool_use"
        else ()
    )
    yield ModelTurn(
        tool_calls=calls,
        message={"role": "assistant", "content": message.content},
        usage=_usage(message),
    )


def extend_chat(*, history: Sequence, turn: ModelTurn, outcomes: Sequence[ToolOutcome]) -> list:
    # 同一輪的工具結果要放在同一則 user 訊息裡，拆開送模型之後會變得不愛平行呼叫工具
    results = [
        {
            "type": "tool_result",
            "tool_use_id": outcome.call.id,
            "content": outcome.content,
            "is_error": outcome.is_error,
        }
        for outcome in outcomes
    ]
    return [*history, turn.message, {"role": "user", "content": results}]


def _usage(message: anthropic.types.Message) -> TokenUsage:
    return TokenUsage(
        input_tokens=message.usage.input_tokens, output_tokens=message.usage.output_tokens
    )


def _ready_client(api_key: str | None) -> anthropic.Anthropic:
    client = _client(api_key)
    # 沒有任何憑證時 SDK 到送出請求才丟 TypeError，先檢查才能給出看得懂的錯誤
    if not (client.api_key or client.auth_token or client.credentials):
        raise LlmError("未設定 Claude API 金鑰：請在 backend/.env 填入 ANTHROPIC_API_KEY")
    return client


@contextmanager
def _translated_errors() -> Iterator[None]:
    try:
        yield
    except anthropic.AuthenticationError as error:
        raise LlmError("Claude API 金鑰無效或未設定（ANTHROPIC_API_KEY）") from error
    except anthropic.RateLimitError as error:
        raise LlmRateLimitError("Claude API 請求過於頻繁，請稍後再試") from error
    except anthropic.APIStatusError as error:
        raise LlmError(f"Claude API 錯誤（HTTP {error.status_code}）") from error
    except anthropic.APIConnectionError as error:
        raise LlmError("連不上 Claude API，請檢查網路") from error
