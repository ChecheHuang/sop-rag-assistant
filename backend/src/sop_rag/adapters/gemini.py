"""呼叫 Gemini 產生回答（串流）。介面與 adapters/claude.py 相同，可用 LLM_PROVIDER 切換。"""

import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache

from google import genai
from google.genai import errors, types

from sop_rag.adapters.llm import LlmError, LlmRateLimitError
from sop_rag.domain.tools import ModelTurn, TokenUsage, ToolCall, ToolOutcome, ToolSpec

logger = logging.getLogger(__name__)

HTTP_UNAUTHORIZED = {401, 403}
HTTP_TOO_MANY_REQUESTS = 429


@lru_cache
def _client(api_key: str) -> genai.Client:
    return genai.Client(api_key=api_key)


def stream_answer(
    *,
    api_key: str | None,
    model: str,
    system: str,
    user_message: str,
    max_tokens: int | None = None,
) -> Iterator[str | TokenUsage]:
    """max_tokens 是 None 時不設上限（用模型的預設）。Gemini 的思考 token 也算在上限裡。"""
    client = _ready_client(api_key)
    usage = TokenUsage()
    finish_reason = None
    with _translated_errors():
        for chunk in client.models.generate_content_stream(
            model=model,
            contents=user_message,
            config=types.GenerateContentConfig(
                system_instruction=system,
                max_output_tokens=max_tokens,
                # 依片段回答不需要深度推理；思考等級高時第一個字要等十幾秒以上
                thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
            ),
        ):
            usage = _latest_usage(chunk=chunk, previous=usage)
            finish_reason = _finish_reason(chunk) or finish_reason
            # 安全過濾或只有思考內容的片段沒有文字
            if chunk.text:
                yield chunk.text
    if finish_reason == types.FinishReason.MAX_TOKENS:
        # 截斷的文字照樣交出去（改寫只用第一行、檢查的格式不對會報失敗），但要留下紀錄，
        # 否則上限設得太小、思考 token 吃掉輸出時沒人知道
        logger.warning("Gemini 的輸出碰到上限被截斷（max_tokens=%s）", max_tokens)
    yield usage


def start_chat(question: str) -> list[types.Content]:
    return [types.Content(role="user", parts=[types.Part(text=question)])]


def stream_turn(
    *, api_key: str | None, model: str, system: str, tools: Sequence[ToolSpec], history: Sequence
) -> Iterator[str | ModelTurn]:
    """助理模式的一輪：逐段送出文字，最後送出這一輪要呼叫的工具。"""
    client = _ready_client(api_key)
    config = types.GenerateContentConfig(
        system_instruction=system,
        thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
        tools=[
            types.Tool(
                function_declarations=[
                    types.FunctionDeclaration(
                        name=t.name,
                        description=t.description,
                        parameters_json_schema=dict(t.input_schema),
                    )
                    for t in tools
                ]
            )
        ],
        # 工具由我們自己的迴圈執行（要驗證引數、記錄步驟），不讓 SDK 代為呼叫
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    parts: list[types.Part] = []
    usage = TokenUsage()
    with _translated_errors():
        for chunk in client.models.generate_content_stream(
            model=model, contents=list(history), config=config
        ):
            usage = _latest_usage(chunk=chunk, previous=usage)
            for part in _parts(chunk):
                parts.append(part)
                if part.text and not part.thought:
                    yield part.text
    calls = tuple(
        ToolCall(
            id=part.function_call.id or "",
            name=part.function_call.name,
            arguments=part.function_call.args or {},
        )
        for part in parts
        if part.function_call
    )
    yield ModelTurn(tool_calls=calls, message=types.Content(role="model", parts=parts), usage=usage)


def extend_chat(*, history: Sequence, turn: ModelTurn, outcomes: Sequence[ToolOutcome]) -> list:
    responses = [
        types.Part.from_function_response(
            name=outcome.call.name,
            response={"error" if outcome.is_error else "result": outcome.content},
            id=outcome.call.id or None,
        )
        for outcome in outcomes
    ]
    return [*history, turn.message, types.Content(role="user", parts=responses)]


def _latest_usage(*, chunk: types.GenerateContentResponse, previous: TokenUsage) -> TokenUsage:
    """Gemini 每一段都可能附上「到目前為止」的用量，最後一次才是總數，所以是取代而不是累加。"""
    usage = chunk.usage_metadata
    if usage is None:
        return previous
    # 思考用的 token 也算輸出計費，但 Gemini 分成兩個欄位；兩個都沒有才是沒拿到
    outputs = [
        count
        for count in (usage.candidates_token_count, usage.thoughts_token_count)
        if count is not None
    ]
    return TokenUsage(
        input_tokens=usage.prompt_token_count, output_tokens=sum(outputs) if outputs else None
    )


def _finish_reason(chunk: types.GenerateContentResponse) -> types.FinishReason | None:
    candidates = chunk.candidates or []
    return candidates[0].finish_reason if candidates else None


def _parts(chunk: types.GenerateContentResponse) -> list[types.Part]:
    candidates = chunk.candidates or []
    content = candidates[0].content if candidates else None
    return list(content.parts or []) if content else []


def _ready_client(api_key: str | None) -> genai.Client:
    if not api_key:
        raise LlmError("未設定 Gemini API 金鑰：請在 backend/.env 填入 GEMINI_API_KEY")
    return _client(api_key)


@contextmanager
def _translated_errors() -> Iterator[None]:
    try:
        yield
    except errors.ClientError as error:
        if error.code in HTTP_UNAUTHORIZED:
            raise LlmError("Gemini API 金鑰無效（GEMINI_API_KEY）") from error
        if error.code == HTTP_TOO_MANY_REQUESTS:
            raise LlmRateLimitError("Gemini API 超過免費額度或請求太頻繁，請稍後再試") from error
        raise LlmError(f"Gemini API 錯誤（HTTP {error.code}）：{error.message}") from error
    except errors.APIError as error:
        raise LlmError(f"Gemini API 暫時無法使用（HTTP {error.code}）") from error
