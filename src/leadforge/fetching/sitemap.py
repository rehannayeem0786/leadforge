"""Sitemap reader used to discover team/about pages that are not linked in nav."""

from __future__ import annotations

import logging
import re
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger("leadforge.sitemap")

_LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.I)
MAX_CHILD_SITEMAPS = 3
MAX_ENTRIES = 5000


async def sitemap_urls(origin: str, timeout_s: float = 10.0) -> list[str]:
    """Return URLs from ``/sitemap.xml`` (following up to 3 child sitemaps).

    Returns ``[]`` on any failure: a sitemap is a nice-to-have, not a dependency.
    """
    headers = {"User-Agent": "LeadForgeBot/1.0 (+https://github.com/)"}
    found: list[str] = []
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_s, connect=5.0), follow_redirects=True, headers=headers
        ) as client:
            response = await client.get(f"{origin}/sitemap.xml")
            if response.status_code != 200 or "<" not in response.text:
                return []
            text = response.text
            locs = _LOC_RE.findall(text)
            children = [loc for loc in locs if loc.lower().endswith(".xml")][:MAX_CHILD_SITEMAPS]
            found.extend(loc for loc in locs if not loc.lower().endswith(".xml"))
            for child in children:
                if "sitemap" not in urlsplit(child).path.lower():
                    continue
                try:
                    sub = await client.get(child)
                    if sub.status_code == 200:
                        found.extend(loc for loc in _LOC_RE.findall(sub.text))
                except httpx.HTTPError:
                    continue
    except Exception as exc:  # noqa: BLE001 - fail soft
        logger.debug("sitemap unavailable: %s", exc)
        return []
    return found[:MAX_ENTRIES]
