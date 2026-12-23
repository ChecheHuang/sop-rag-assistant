import pytest

from sop_rag.adapters.llm import LlmError
from sop_rag.config import Settings
from sop_rag.services.generation import build_generator, model_name


def settings(**overrides):
    # _env_file=None：不讀開發者本機的 backend/.env，測試結果才不會因人而異
    return Settings(_env_file=None, anthropic_api_key="", gemini_api_key="", **overrides)


@pytest.mark.parametrize(
    ("provider", "message"),
    [("claude", "ANTHROPIC_API_KEY"), ("gemini", "GEMINI_API_KEY")],
)
def test_missing_key_raises_provider_specific_error(provider, message, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    generate = build_generator(settings(llm_provider=provider))

    with pytest.raises(LlmError, match=message):
        list(generate("問題"))


def test_model_name_follows_provider():
    assert model_name(settings(llm_provider="claude")) == "claude-haiku-5-5"
    assert model_name(settings(llm_provider="gemini", gemini_model="g-test")) == "g-test"
