class LlmError(RuntimeError):
    """呼叫 LLM 失敗；訊息是給使用者看的。各家 adapter 都把自己的例外轉成這個。"""


class LlmRateLimitError(LlmError):
    """超過請求頻率或額度；等一下再試通常就會成功（例如 Gemini 免費版每分鐘 15 次）。"""
