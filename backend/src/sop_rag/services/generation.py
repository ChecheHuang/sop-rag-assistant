"""依設定選擇 LLM 供應商，組出「使用者訊息 → 逐段回答文字」的 Generator。

回答、改寫追問、檢查忠實度各用一個 Generator，差別只在系統提示；
三家 adapter 都只要提供 stream_answer。
"""

from collections.abc import Callable, Iterator

from sop_rag.adapters import claude, gemini, ollama
from sop_rag.config import Settings
from sop_rag.domain.conversation import REWRITE_SYSTEM_PROMPT
from sop_rag.domain.faithfulness import FAITHFULNESS_SYSTEM_PROMPT
from sop_rag.domain.prompting import SYSTEM_PROMPT
from sop_rag.domain.tools import TokenUsage

# 逐段送出文字，最後送出這次的 token 用量
Generator = Callable[[str], Iterator[str | TokenUsage]]

# 供應商 → (adapter, 從設定取出這家的連線參數)；新增供應商只要在這裡加一列。
# 雲端的兩家靠金鑰，地端的 Ollama 靠位址，所以連線參數各家不同，原樣傳給 adapter
PROVIDERS = {
    "claude": (claude, lambda s: {"api_key": s.anthropic_api_key or None, "model": s.llm_model}),
    "gemini": (gemini, lambda s: {"api_key": s.gemini_api_key or None, "model": s.gemini_model}),
    "ollama": (ollama, lambda s: {"base_url": s.ollama_base_url, "model": s.ollama_model}),
}


def build_prompted(*, settings: Settings, system: str) -> Generator:
    """用這個系統提示呼叫設定的供應商。"""
    adapter, connection_of = PROVIDERS[settings.llm_provider]
    return lambda user_message: adapter.stream_answer(
        **connection_of(settings), system=system, user_message=user_message
    )


def build_generator(settings: Settings) -> Generator:
    return build_prompted(settings=settings, system=SYSTEM_PROMPT)


def build_rewriter(settings: Settings) -> Generator:
    return build_prompted(settings=settings, system=REWRITE_SYSTEM_PROMPT)


def build_checker(settings: Settings) -> Generator:
    return build_prompted(settings=settings, system=FAITHFULNESS_SYSTEM_PROMPT)


def model_name(settings: Settings) -> str:
    _, connection_of = PROVIDERS[settings.llm_provider]
    return connection_of(settings)["model"]
