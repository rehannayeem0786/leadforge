"""Small text utilities shared by the cleaner, extractors and verifier."""

from __future__ import annotations

import html as html_lib
import re

_WS_RE = re.compile(r"[ \t\u00a0\u200b]+")
_BLANKLINES_RE = re.compile(r"\n{3,}")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def normalize_text(text: str) -> str:
    """Collapse whitespace so quotes can be compared with source pages."""
    text = html_lib.unescape(text or "")
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2014", "-").replace("\u2013", "-")
    text = _WS_RE.sub(" ", text)
    return text.strip().lower()


def clean_markdown(text: str) -> str:
    """Remove nav repeats, empty lines and stray symbols from extracted text."""
    if not text:
        return ""
    lines: list[str] = []
    seen_repeats: dict[str, int] = {}
    for raw in text.splitlines():
        line = _WS_RE.sub(" ", raw).strip()
        if not line:
            lines.append("")
            continue
        stripped = line.lstrip("#>*-+ ").strip()
        if len(stripped) < 3:
            continue
        if re.fullmatch(r"[|\-_=*·•–—\s]{3,}", stripped):
            continue
        if is_boilerplate_line(stripped):
            continue
        # Navigation menus repeat the same label many times across sections.
        count = seen_repeats.get(stripped.lower(), 0) + 1
        seen_repeats[stripped.lower()] = count
        if count > 2 and len(stripped) < 60:
            continue
        lines.append(line)
    joined = "\n".join(lines)
    return _BLANKLINES_RE.sub("\n\n", joined).strip()


_BOILERPLATE_PATTERNS = (
    "cookie",
    "we use cookies",
    "accept all",
    "subscribe to our newsletter",
    "sign up for our newsletter",
    "all rights reserved",
    "privacy policy",
    "terms of service",
    "terms of use",
    "do not sell my",
    "javascript is disabled",
    "enable javascript",
    "skip to content",
    "this site uses",
    "by clicking",
)


def is_boilerplate_line(line: str) -> bool:
    lowered = line.lower()
    if len(lowered) > 120:
        return False
    return any(pattern in lowered for pattern in _BOILERPLATE_PATTERNS)


def first_sentences(text: str, limit: int = 2, max_chars: int = 320) -> str:
    """Return the first ``limit`` sentences, capped to ``max_chars``."""
    text = normalize_markdown_spacing(text)
    if not text:
        return ""
    sentences = _SENTENCE_SPLIT_RE.split(text)
    picked = " ".join(s.strip() for s in sentences[:limit] if s.strip())
    if len(picked) > max_chars:
        picked = picked[: max_chars - 1].rsplit(" ", 1)[0] + "..."
    return picked


def normalize_markdown_spacing(text: str) -> str:
    text = (text or "").replace("\r\n", "\n")
    text = re.sub(r"\n{2,}", " ", text)
    text = _WS_RE.sub(" ", text)
    return text.strip()


def word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", text or ""))
