"""依設定選擇 LLM 供應商，組出「使用者訊息 → 逐段回答文字」的 Generator。"""

from collections.abc import Callable, Iterator

from sop_rag.adapters import claude, gemini
from sop_rag.config import Settings
from sop_rag.domain.prompting import SYSTEM_PROMPT

Generator = Callable[[str], Iterator[str]]

# 供應商 → (串流函式, 取金鑰, 取模型)；新增供應商只要在這裡加一列
PROVIDERS = {
    "claude": (claude.stream_answer, lambda s: s.anthropic_api_key, lambda s: s.llm_model),
    "gemini": (gemini.stream_answer, lambda s: s.gemini_api_key, lambda s: s.gemini_model),
}


def build_generator(settings: Settings) -> Generator:
    stream_answer, api_key_of, model_of = PROVIDERS[settings.llm_provider]
    return lambda user_message: stream_answer(
        api_key=api_key_of(settings) or None,
        model=model_of(settings),
        system=SYSTEM_PROMPT,
        user_message=user_message,
    )


def model_name(settings: Settings) -> str:
    _, _, model_of = PROVIDERS[settings.llm_provider]
    return model_of(settings)
