"""robots.txt gate.

Parsers are cached per origin, and a missing/unreadable robots.txt means
"allowed" (the RFC 9309 behaviour most sites expect).
"""

from __future__ import annotations

import asyncio
import logging
import urllib.robotparser
from urllib.parse import urlsplit

import httpx

from leadforge.config import ROBOTS_AGENT, Settings

logger = logging.getLogger("leadforge.robots")


class RobotsGate:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._enabled = settings.respect_robots
        self._parsers: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._timeout = httpx.Timeout(8.0, connect=5.0)

    async def allowed(self, url: str) -> bool:
        if not self._enabled:
            return True
        parser = await self._parser_for(url)
        if parser is None:
            return True
        try:
            return parser.can_fetch(f"{ROBOTS_AGENT}/1.0", url)
        except Exception:  # noqa: BLE001 - malformed rules never block a run
            return True

    async def crawl_delay(self, url: str) -> float:
        if not self._enabled:
            return 0.0
        parser = await self._parser_for(url)
        try:
            delay = parser.crawl_delay(f"{ROBOTS_AGENT}/1.0") if parser else None
        except Exception:  # noqa: BLE001
            delay = None
        return min(float(delay or 0.0), 5.0)

    async def _parser_for(self, url: str) -> urllib.robotparser.RobotFileParser | None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self._parsers:
            return self._parsers[origin]
        lock = self._locks.setdefault(origin, asyncio.Lock())
        async with lock:
            if origin in self._parsers:
                return self._parsers[origin]
            parser: urllib.robotparser.RobotFileParser | None = None
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout,
                    follow_redirects=True,
                    headers={"User-Agent": ROBOTS_AGENT},
                ) as client:
                    response = await client.get(f"{origin}/robots.txt")
                if response.status_code == 200 and response.text.strip():
                    parser = urllib.robotparser.RobotFileParser()
                    parser.parse(response.text.splitlines())
                    logger.debug("robots.txt loaded for %s", origin)
            except Exception as exc:  # noqa: BLE001 - fail open
                logger.debug("robots.txt unavailable for %s (%s); allowing", origin, exc)
            self._parsers[origin] = parser
            return parser
