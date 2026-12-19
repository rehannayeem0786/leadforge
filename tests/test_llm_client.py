"""Wire format for the two OpenAI-compatible providers (no network calls)."""

from __future__ import annotations

import pytest

from leadforge.config import Settings
from leadforge.llm.client import LLMClient, LLMError

BASE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}


def make_client(provider: str = "groq") -> LLMClient:
    return LLMClient(provider, "test-model", "secret", BASE_URLS[provider])


def test_groq_request_uses_the_chat_completions_shape() -> None:
    request = make_client("groq")._build_request("system text", "user text")
    assert request["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert request["headers"]["Authorization"] == "Bearer secret"
    payload = request["payload"]
    assert payload["model"] == "test-model"
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["messages"][0] == {"role": "system", "content": "system text"}
    assert payload["messages"][1] == {"role": "user", "content": "user text"}


def test_openrouter_request_adds_attribution_headers() -> None:
    request = make_client("openrouter")._build_request("s", "u")
    assert request["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert request["headers"]["X-Title"] == "LeadForge"
    assert request["headers"]["Authorization"] == "Bearer secret"


def test_json_mode_can_be_disabled_for_picky_models() -> None:
    client = make_client("openrouter")
    client._json_mode = False
    assert "response_format" not in client._build_request("s", "u")["payload"]


def test_parse_response_reads_openai_usage() -> None:
    completion = make_client("groq")._parse_response(
        {
            "choices": [{"message": {"content": '{"company_name": "Acme"}'}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30},
        },
        1,
    )
    assert completion.text.startswith('{"company_name"')
    assert (completion.tokens_in, completion.tokens_out) == (120, 30)
    assert (completion.provider, completion.model) == ("groq", "test-model")


def test_parse_response_rejects_an_empty_completion() -> None:
    with pytest.raises(LLMError):
        make_client("openrouter")._parse_response({"choices": []}, 1)


def test_from_settings_returns_none_without_a_key() -> None:
    settings = Settings(_env_file=None, groq_api_key=None, openrouter_api_key=None)
    assert LLMClient.from_settings(settings) is None


async def test_client_closes_cleanly() -> None:
    await make_client("groq").close()
