"""Async HTTP fetcher used as the fallback when the browser is unavailable.

Retries transient failures with exponential backoff and jitter, honours small
``Retry-After`` values, and never raises: every problem is returned as a
:class:`FetchResult` with ``error`` set.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time

import httpx

from leadforge.config import Settings
from leadforge.fetching.base import FetchResult
from leadforge.fetching.detect import detect_block

logger = logging.getLogger("leadforge.fetch")

#: HTTP/2 needs the optional ``h2`` dependency (``pip install httpx[http2]``).
try:  # pragma: no cover - depends on the environment
    import h2  # noqa: F401

    HTTP2_ENABLED = True
except ImportError:  # pragma: no cover
    HTTP2_ENABLED = False
    logger.debug("h2 is not installed; falling back to HTTP/1.1")

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3
MAX_RETRY_AFTER_S = 8.0


class HttpFetcher:
    """Thin, well-behaved httpx wrapper."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> HttpFetcher:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def start(self) -> None:
        if self._client is not None:
            return
        self._client = httpx.AsyncClient(
            follow_redirects=True,
            http2=HTTP2_ENABLED,
            timeout=httpx.Timeout(self._settings.request_timeout_s, connect=10.0),
            headers={
                "User-Agent": self._settings.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
                "Upgrade-Insecure-Requests": "1",
            },
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def fetch(self, url: str) -> FetchResult:
        """GET ``url`` with retries. Returns a result object, never raises."""
        if self._client is None:
            await self.start()
        assert self._client is not None

        started = time.perf_counter()
        last_error = "unknown error"
        last_status: int | None = None

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = await self._client.get(url)
                last_status = response.status_code
                blocked = detect_block(response.status_code, response.text, dict(response.headers))
                if response.status_code in RETRY_STATUS and attempt < MAX_ATTEMPTS:
                    await asyncio.sleep(self._delay(attempt, response.headers.get("retry-after")))
                    continue
                if response.status_code >= 400:
                    return FetchResult(
                        url=url,
                        final_url=str(response.url),
                        status=response.status_code,
                        via="http",
                        elapsed_ms=int((time.perf_counter() - started) * 1000),
                        error=f"HTTP {response.status_code}",
                        blocked=blocked,
                    )
                return FetchResult(
                    url=url,
                    final_url=str(response.url),
                    status=response.status_code,
                    html=response.text,
                    via="http",
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                    blocked=blocked,
                )
            except httpx.TimeoutException:
                last_error = f"timeout after {self._settings.request_timeout_s:.0f}s"
                logger.debug("%s attempt %d: %s", url, attempt, last_error)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                logger.debug("%s attempt %d: %s", url, attempt, last_error)
            if attempt < MAX_ATTEMPTS:
                await asyncio.sleep(self._delay(attempt))

        return FetchResult(
            url=url,
            status=last_status,
            via="http",
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            error=last_error,
        )

    @staticmethod
    def _delay(attempt: int, retry_after: str | None = None) -> float:
        if retry_after:
            try:
                return min(float(retry_after), MAX_RETRY_AFTER_S)
            except ValueError:
                pass
        base = min(6.0, 0.8 * (2 ** (attempt - 1)))
        return base * (0.6 + random.random() * 0.8)  # noqa: S311 - jitter, not crypto
