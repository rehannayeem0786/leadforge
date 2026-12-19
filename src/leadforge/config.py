"""Runtime settings, loaded from environment variables and an optional `.env` file.

Every value has a working default so the agent runs with zero configuration.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderName = Literal["auto", "groq", "openrouter", "none"]

#: Every provider the CLI accepts (``auto`` and ``none`` are modes, not vendors).
VALID_PROVIDERS: tuple[str, ...] = ("auto", "groq", "openrouter", "none")

#: Sensible default model per provider (override with ``LLM_MODEL``).
DEFAULT_MODELS: dict[str, str] = {
    "groq": "openai/gpt-oss-120b",
    "openrouter": "meta-llama/llama-3.3-70b-instruct",
}

#: Base URLs for OpenAI-compatible chat-completion endpoints.
OPENAI_COMPAT_BASE_URLS: dict[str, str] = {
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}

#: Optional attribution headers OpenRouter shows on its dashboard.
OPENROUTER_ATTRIBUTION: dict[str, str] = {"X-Title": "LeadForge"}

#: Fetcher identity. The token after "LeadForgeBot/" is what robots.txt sees.
ROBOTS_AGENT = "LeadForgeBot"
BOT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class Settings(BaseSettings):
    """All tunables in one place. Env var names are the upper-cased field names."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_ignore_empty=True,
    )

    # --- LLM ---------------------------------------------------------------
    llm_provider: ProviderName = "auto"
    llm_model: str | None = None
    llm_temperature: float = 0.1
    llm_max_tokens: int = 2000
    llm_timeout_s: float = 90.0
    llm_max_retries: int = 2

    groq_api_key: str | None = None
    openrouter_api_key: str | None = None

    # --- Optional search enrichment ----------------------------------------
    tavily_api_key: str | None = None
    serper_api_key: str | None = None
    enable_search: bool = True
    search_timeout_s: float = 12.0

    # --- Crawler -----------------------------------------------------------
    max_pages: int = 6
    concurrency: int = 4
    request_timeout_s: float = 25.0
    browser_enabled: bool = True
    respect_robots: bool = True
    user_agent: str = BOT_USER_AGENT
    budget_chars: int = 28000
    page_char_limit: int = 9000
    #: Groq's free tier allows 8000 tokens per minute, so a 28k-char prompt is
    #: rejected outright. Keeping Groq prompts near 3k tokens avoids that
    #: wasted round trip; OpenRouter keeps the full ``budget_chars``.
    groq_budget_chars: int = 12000

    # --- Output / cache ----------------------------------------------------
    output_dir: Path = Path("output")
    cache_enabled: bool = True
    cache_dir: Path = Path(".cache/pages")
    log_level: str = "INFO"

    # ------------------------------------------------------------------ API
    def api_key_for(self, provider: str) -> str | None:
        """Return the configured key for ``provider`` (``None`` when missing)."""
        return {
            "groq": self.groq_api_key,
            "openrouter": self.openrouter_api_key,
        }.get(provider)

    def resolve_providers(self) -> list[tuple[str, str, str, str]]:
        """Ordered list of usable ``(provider, model, api_key, base_url)`` tuples.

        In ``auto`` mode returns Groq first (fastest), then OpenRouter as an
        automatic fallback vendor when both keys are configured.
        """
        requested = self.llm_provider
        if requested == "none":
            return []
        order: list[str] = ["groq", "openrouter"] if requested == "auto" else [requested]
        resolved: list[tuple[str, str, str, str]] = []
        for name in order:
            key = self.api_key_for(name)
            if key:
                # Apply custom LLM_MODEL override only to the primary vendor.
                model = (
                    self.llm_model
                    if (self.llm_model and (requested != "auto" or not resolved))
                    else DEFAULT_MODELS[name]
                )
                resolved.append((name, model, key, OPENAI_COMPAT_BASE_URLS[name]))
        return resolved

    def resolve_provider(self) -> tuple[str, str, str | None, str | None]:
        """Pick the primary active provider (backwards-compatible helper)."""
        resolved = self.resolve_providers()
        if not resolved:
            return "none", "heuristic", None, None
        return resolved[0]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings instance (also used by tests via ``get_settings.cache_clear()``)."""
    return Settings()
