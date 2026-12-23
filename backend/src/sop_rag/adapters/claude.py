"""呼叫 Claude 產生回答（串流）。"""

from collections.abc import Iterator
from functools import lru_cache

import anthropic

from sop_rag.adapters.llm import LlmError, LlmRateLimitError

MAX_TOKENS = 8000


@lru_cache
def _client(api_key: str | None) -> anthropic.Anthropic:
    # api_key 為 None 時，SDK 會自己從 ANTHROPIC_API_KEY 等環境變數找憑證
    return anthropic.Anthropic(api_key=api_key)


def stream_answer(
    *, api_key: str | None, model: str, system: str, user_message: str
) -> Iterator[str]:
    client = _client(api_key)
    # 沒有任何憑證時 SDK 到送出請求才丟 TypeError，先檢查才能給出看得懂的錯誤
    if not (client.api_key or client.auth_token or client.credentials):
        raise LlmError("未設定 Claude API 金鑰：請在 backend/.env 填入 ANTHROPIC_API_KEY")
    try:
        with client.messages.stream(
            model=model,
            max_tokens=MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": user_message}],
            # 依片段回答不需要深度推理，low 讓回應更快、更省 token
            output_config={"effort": "low"},
        ) as stream:
            yield from stream.text_stream
            if stream.get_final_message().stop_reason == "refusal":
                raise LlmError("模型拒絕回答這個問題")
    except anthropic.AuthenticationError as error:
        raise LlmError("Claude API 金鑰無效或未設定（ANTHROPIC_API_KEY）") from error
    except anthropic.RateLimitError as error:
        raise LlmRateLimitError("Claude API 請求過於頻繁，請稍後再試") from error
    except anthropic.APIStatusError as error:
        raise LlmError(f"Claude API 錯誤（HTTP {error.status_code}）") from error
    except anthropic.APIConnectionError as error:
        raise LlmError("連不上 Claude API，請檢查網路") from error
