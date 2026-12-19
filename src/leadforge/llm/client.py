"""Chat client for the two supported providers: Groq and OpenRouter.

Both expose the same OpenAI-compatible ``/chat/completions`` contract, so a
single code path covers them; only the base URL, API key and optional
attribution headers differ. The client retries transient failures with
backoff, degrades gracefully when a model rejects JSON mode, and records
every call in the cost ledger.
"""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass

import httpx

from leadforge.config import OPENROUTER_ATTRIBUTION, Settings
from leadforge.telemetry import CostLedger
from leadforge.tokens import count_tokens

logger = logging.getLogger("leadforge.llm")

RETRYABLE = {408, 409, 425, 429, 500, 502, 503, 504, 529}


class LLMError(RuntimeError):
    """Raised when a completion cannot be obtained."""


@dataclass(slots=True)
class Completion:
    text: str
    tokens_in: int
    tokens_out: int
    provider: str
    model: str


class LLMClient:
    def __init__(
        self,
        provider: str,
        model: str,
        api_key: str | None,
        base_url: str | None,
        *,
        temperature: float = 0.1,
        max_tokens: int = 2000,
        timeout: float = 90.0,
        max_retries: int = 2,
        ledger: CostLedger | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self._api_key = api_key
        self._base_url = (base_url or "").rstrip("/")
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._max_retries = max(0, max_retries)
        self._ledger = ledger
        self._json_mode = True  # turned off if the model rejects response_format
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0))

    @classmethod
    def from_settings(
        cls, settings: Settings, ledger: CostLedger | None = None
    ) -> LLMClient | None:
        """Build a client from settings, or ``None`` when no provider is configured."""
        provider, model, api_key, base_url = settings.resolve_provider()
        if provider == "none":
            return None
        return cls(
            provider,
            model,
            api_key,
            base_url,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
            timeout=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
            ledger=ledger,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> LLMClient:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    # ------------------------------------------------------------------ calls
    async def complete_json(self, system: str, user: str) -> Completion:
        """Send one chat request and return the text completion."""
        last_error = "no attempt made"
        for attempt in range(1, self._max_retries + 2):
            try:
                request = self._build_request(system, user)
                response = await self._client.post(
                    request["url"], headers=request["headers"], json=request["payload"]
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:160]}"
                logger.debug("%s attempt %d failed: %s", self.provider, attempt, last_error)
                if attempt <= self._max_retries:
                    await asyncio.sleep(self._backoff(attempt))
                continue

            if response.status_code in RETRYABLE and attempt <= self._max_retries:
                wait = self._backoff(attempt, response.headers.get("retry-after"))
                logger.debug(
                    "%s returned %s, retrying in %.1fs", self.provider, response.status_code, wait
                )
                await asyncio.sleep(wait)
                continue
            if (
                response.status_code == 400
                and self._json_mode
                and "response_format" in response.text.lower()
                and attempt <= self._max_retries
            ):
                # Some OpenRouter models do not implement JSON mode; the prompt
                # already asks for a bare object and parse_json_object recovers it.
                logger.debug(
                    "%s rejected response_format; retrying without JSON mode", self.provider
                )
                self._json_mode = False
                continue
            if response.status_code >= 400:
                snippet = response.text[:300].replace("\n", " ")
                raise LLMError(f"{self.provider} HTTP {response.status_code}: {snippet}")
            return self._parse_response(response.json(), attempt)
        raise LLMError(f"{self.provider} request failed after retries: {last_error}")

    # --------------------------------------------------------------- internals
    def _build_request(self, system: str, user: str) -> dict:
        payload: dict = {
            "model": self.model,
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if self._json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {
            "Authorization": f"Bearer {self._api_key or ''}",
            "content-type": "application/json",
        }
        if self.provider == "openrouter":
            # Optional attribution: shows "LeadForge" in the OpenRouter activity log.
            headers.update(OPENROUTER_ATTRIBUTION)
        return {
            "url": f"{self._base_url}/chat/completions",
            "headers": headers,
            "payload": payload,
        }

    def _parse_response(self, data: dict, attempt: int) -> Completion:
        choices = data.get("choices") or []
        message = (choices[0].get("message") if choices else {}) or {}
        text = message.get("content") or ""
        usage = data.get("usage") or {}
        tokens_in = int(usage.get("prompt_tokens") or 0)
        tokens_out = int(usage.get("completion_tokens") or 0)
        if not text:
            raise LLMError(f"{self.provider} returned an empty completion")
        if self._ledger is not None:
            # Some OpenAI-compatible servers omit usage; fall back to local counting.
            self._ledger.record(
                self.provider,
                self.model,
                tokens_in or count_tokens(text),
                tokens_out or count_tokens(text),
                attempt=attempt,
            )
        return Completion(
            text=text,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            provider=self.provider,
            model=self.model,
        )

    @staticmethod
    def _backoff(attempt: int, retry_after: str | None = None) -> float:
        if retry_after:
            try:
                return min(float(retry_after), 8.0)
            except ValueError:
                pass
        return min(8.0, 1.0 * (2 ** (attempt - 1))) * (0.7 + random.random() * 0.6)  # noqa: S311
