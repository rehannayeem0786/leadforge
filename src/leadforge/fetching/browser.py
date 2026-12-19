"""Playwright-based fetcher for JavaScript-rendered pages.

One Chromium instance is shared per run; each fetch gets its own page from a
shared context. Heavy resources (images, media, fonts) are blocked because the
pipeline only needs text. If Playwright or its browser binary is missing, the
fetcher reports itself unavailable and the caller falls back to HTTP.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress

from leadforge.config import Settings
from leadforge.fetching.base import FetchResult
from leadforge.fetching.detect import detect_block

logger = logging.getLogger("leadforge.browser")

#: Hide the most obvious automation flags. This is politeness, not evasion:
#: robots.txt is still honoured and no challenge is ever solved.
_STEALTH_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
window.chrome = window.chrome || {runtime: {}};
"""

_BLOCKED_RESOURCES = {"image", "media", "font"}


class BrowserFetcher:
    """Async wrapper around a reusable headless Chromium."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._playwright = None
        self._browser = None
        self._context = None
        self._semaphore = asyncio.Semaphore(max(1, min(4, settings.concurrency)))
        self.available = False
        self.unavailable_reason: str | None = None

    async def __aenter__(self) -> BrowserFetcher:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def start(self) -> None:
        if self._browser is not None:
            return
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            self.unavailable_reason = "playwright package is not installed"
            logger.warning("Browser disabled: %s", self.unavailable_reason)
            return

        try:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=True,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--disable-dev-shm-usage",
                    "--no-sandbox",
                ],
            )
            self._context = await self._browser.new_context(
                user_agent=self._settings.user_agent,
                viewport={"width": 1366, "height": 900},
                locale="en-US",
                timezone_id="Asia/Kolkata",
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
            )
            await self._context.add_init_script(_STEALTH_SCRIPT)
            await self._context.route("**/*", self._route)
            self.available = True
            logger.debug("Chromium ready (%s)", self._browser.version)
        except Exception as exc:  # noqa: BLE001 - any launch failure downgrades to HTTP
            self.unavailable_reason = f"chromium launch failed: {exc}"
            logger.warning("Browser disabled: %s", self.unavailable_reason)
            await self.close()

    async def close(self) -> None:
        for closer in (self._context, self._browser):
            try:
                if closer is not None:
                    await closer.close()
            except Exception:  # noqa: BLE001 - best effort teardown
                pass
        if self._playwright is not None:
            with suppress(Exception):  # best effort teardown
                await self._playwright.stop()
        self._context = self._browser = self._playwright = None
        self.available = False

    async def _route(self, route, request) -> None:  # type: ignore[no-untyped-def]
        if request.resource_type in _BLOCKED_RESOURCES:
            await route.abort()
        else:
            await route.continue_()

    async def fetch(self, url: str) -> FetchResult:
        """Render ``url`` and return the final DOM. Never raises."""
        if not self.available:
            return FetchResult(
                url=url, via="browser", error=self.unavailable_reason or "unavailable"
            )
        assert self._context is not None

        async with self._semaphore:
            started = time.perf_counter()
            page = None
            timeout_ms = int(self._settings.request_timeout_s * 1000)
            try:
                page = await self._context.new_page()
                page.set_default_timeout(timeout_ms)
                response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                # Give client-side rendering a chance, but never block the run on it.
                with suppress(Exception):  # analytics beacons keep sockets open
                    await page.wait_for_load_state("networkidle", timeout=4000)
                with suppress(Exception):
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await page.wait_for_timeout(450)
                html = await page.content()
                status = response.status if response else None
                blocked = detect_block(status, html)
                return FetchResult(
                    url=url,
                    final_url=page.url,
                    status=status,
                    html=html,
                    via="browser",
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                    blocked=blocked,
                    error=None
                    if status and status < 400
                    else (f"HTTP {status}" if status else None),
                )
            except Exception as exc:  # noqa: BLE001 - timeouts, crashes, aborted nav
                first_line = str(exc).splitlines()[0][:160]
                return FetchResult(
                    url=url,
                    via="browser",
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                    error=f"{type(exc).__name__}: {first_line}",
                )
            finally:
                if page is not None:
                    with suppress(Exception):
                        await page.close()
