"""Heuristics for spotting bot walls and JS-only interstitials.

The goal is not to defeat protection, only to recognise it quickly and record a
useful warning instead of feeding a captcha page to the LLM.
"""

from __future__ import annotations

import re

BLOCK_STATUS = {401, 403, 407, 429, 503}

#: Lower-cased snippets that only appear on challenge / blocked pages.
BLOCK_MARKERS: tuple[str, ...] = (
    "just a moment...",
    "attention required! | cloudflare",
    "cf-browser-verification",
    "checking your browser before accessing",
    "please enable cookies",
    "verify you are human",
    "are you a robot",
    "request unsuccessful. incapsula",
    "ddos protection by cloudflare",
    "perimeterx",
    "px-captcha",
    "enable javascript and cookies to continue",
    "unusual traffic from your computer network",
    "this site is protected by recaptcha",
    "access to this page has been denied",
)

_CAPTCHA_RE = re.compile(r"(g-recaptcha|hcaptcha|cf-turnstile|challenge-form)", re.I)


def detect_block(
    status: int | None, html: str, headers: dict[str, str] | None = None
) -> str | None:
    """Return a reason when the response looks blocked, otherwise ``None``.

    Small pages are checked for challenge markers; large pages are only judged
    by status code so a marketing page mentioning "captcha" is not misread.
    """
    headers = {k.lower(): v for k, v in (headers or {}).items()}
    if headers.get("cf-mitigated") == "challenge":
        return "cloudflare challenge (cf-mitigated header)"
    if status in BLOCK_STATUS:
        return f"HTTP {status}"
    if not html:
        return None
    if len(html) < 12000:
        lowered = html.lower()
        for marker in BLOCK_MARKERS:
            if marker in lowered:
                return f"challenge page ({marker})"
        if _CAPTCHA_RE.search(lowered):
            return "captcha widget"
    return None
