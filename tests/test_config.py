"""Provider selection: exactly two vendors (Groq, OpenRouter) plus auto/none."""

from __future__ import annotations

import pytest

from leadforge.config import DEFAULT_MODELS, OPENAI_COMPAT_BASE_URLS, Settings
from leadforge.telemetry import price_for


def make_settings(**overrides: object) -> Settings:
    """Settings isolated from the developer's .env / shell environment."""
    base: dict[str, object] = {
        "_env_file": None,
        "groq_api_key": None,
        "openrouter_api_key": None,
        "llm_model": None,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_no_keys_means_heuristic_mode() -> None:
    assert make_settings().resolve_provider() == ("none", "heuristic", None, None)


def test_groq_key_selects_groq() -> None:
    provider, model, key, base_url = make_settings(groq_api_key="gsk_test").resolve_provider()
    assert (provider, key) == ("groq", "gsk_test")
    assert model == DEFAULT_MODELS["groq"]
    assert base_url == OPENAI_COMPAT_BASE_URLS["groq"]


def test_openrouter_is_used_when_it_is_the_only_key() -> None:
    provider, model, key, base_url = make_settings(
        openrouter_api_key="sk-or-test"
    ).resolve_provider()
    assert (provider, key) == ("openrouter", "sk-or-test")
    assert model == DEFAULT_MODELS["openrouter"]
    assert base_url == "https://openrouter.ai/api/v1"


def test_auto_prefers_groq_then_openrouter() -> None:
    both = make_settings(groq_api_key="gsk", openrouter_api_key="sk-or")
    assert both.resolve_provider()[0] == "groq"
    pinned = make_settings(
        groq_api_key="gsk", openrouter_api_key="sk-or", llm_provider="openrouter"
    )
    assert pinned.resolve_provider()[0] == "openrouter"


def test_explicit_provider_needs_its_own_key() -> None:
    settings = make_settings(groq_api_key="gsk", llm_provider="openrouter")
    assert settings.resolve_provider() == ("none", "heuristic", None, None)


def test_llm_model_override_wins() -> None:
    settings = make_settings(
        openrouter_api_key="sk-or", llm_model="meta-llama/llama-3.1-8b-instruct:free"
    )
    assert settings.resolve_provider()[1] == "meta-llama/llama-3.1-8b-instruct:free"


def test_unsupported_providers_are_rejected() -> None:
    with pytest.raises(ValueError):
        make_settings(llm_provider="openai")
    with pytest.raises(ValueError):
        make_settings(llm_provider="ollama")


@pytest.mark.parametrize(
    ("model", "provider", "expected"),
    [
        ("meta-llama/llama-3.3-70b-instruct", None, (0.59, 0.79)),
        ("meta-llama/llama-3.3-70b-instruct:free", None, (0.0, 0.0)),
        ("openai/gpt-oss-120b", "groq", (0.15, 0.75)),
        ("openai/gpt-oss-120b", "openrouter", (0.037, 0.17)),
        ("openai/gpt-oss-120b", None, (0.037, 0.17)),
        ("heuristic", None, (0.0, 0.0)),
        ("some/unknown-model", None, (0.0, 0.0)),
    ],
)
def test_price_table_covers_both_vendors(
    model: str, provider: str | None, expected: tuple[float, float]
) -> None:
    assert price_for(model, provider) == expected


def test_groq_defaults_to_a_model_that_exists_on_groq() -> None:
    # Groq retired the llama-3.3 family; gpt-oss-120b is the current flagship.
    assert DEFAULT_MODELS["groq"] == "openai/gpt-oss-120b"
    assert "/" in DEFAULT_MODELS["openrouter"]  # OpenRouter slugs are vendor-prefixed
