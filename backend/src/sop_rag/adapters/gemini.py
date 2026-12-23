"""呼叫 Gemini 產生回答（串流）。介面與 adapters/claude.py 相同，可用 LLM_PROVIDER 切換。"""

from collections.abc import Iterator
from functools import lru_cache

from google import genai
from google.genai import errors, types

from sop_rag.adapters.llm import LlmError, LlmRateLimitError

HTTP_UNAUTHORIZED = {401, 403}
HTTP_TOO_MANY_REQUESTS = 429


@lru_cache
def _client(api_key: str) -> genai.Client:
    return genai.Client(api_key=api_key)


def stream_answer(
    *, api_key: str | None, model: str, system: str, user_message: str
) -> Iterator[str]:
    if not api_key:
        raise LlmError("未設定 Gemini API 金鑰：請在 backend/.env 填入 GEMINI_API_KEY")
    try:
        for chunk in _client(api_key).models.generate_content_stream(
            model=model,
            contents=user_message,
            config=types.GenerateContentConfig(
                system_instruction=system,
                # 依片段回答不需要深度推理；思考等級高時第一個字要等十幾秒以上
                thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
            ),
        ):
            # 安全過濾或只有思考內容的片段沒有文字
            if chunk.text:
                yield chunk.text
    except errors.ClientError as error:
        if error.code in HTTP_UNAUTHORIZED:
            raise LlmError("Gemini API 金鑰無效（GEMINI_API_KEY）") from error
        if error.code == HTTP_TOO_MANY_REQUESTS:
            raise LlmRateLimitError("Gemini API 超過免費額度或請求太頻繁，請稍後再試") from error
        raise LlmError(f"Gemini API 錯誤（HTTP {error.code}）：{error.message}") from error
    except errors.APIError as error:
        raise LlmError(f"Gemini API 暫時無法使用（HTTP {error.code}）") from error
