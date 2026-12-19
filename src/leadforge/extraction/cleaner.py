"""HTML -> clean markdown.

Strategy: strip everything the model never needs, then let trafilatura pick the
main content; if that yields too little text, fall back to a text-density scan
over container elements. JSON-LD and meta tags are kept separately because they
are compact, high-precision facts.
"""

from __future__ import annotations

import json
import logging
import re

from bs4 import BeautifulSoup

from leadforge.extraction.text import clean_markdown, normalize_markdown_spacing
from leadforge.models import PageContent

logger = logging.getLogger("leadforge.clean")

JUNK_TAGS = (
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "template",
    "canvas",
    "form",
    "button",
    "select",
    "input",
    "video",
    "audio",
    "picture",
)

BOILERPLATE_SELECTORS = (
    "nav",
    "header",
    "footer",
    "aside",
    "[role=navigation]",
    "[role=banner]",
    "[role=contentinfo]",
    "[aria-label*='cookie' i]",
    "[class*='cookie']",
    "[id*='cookie']",
    "[class*='newsletter']",
    "[class*='breadcrumb']",
    "[class*='sidebar']",
)

MAIN_SELECTORS = ("main", "[role=main]", "article", "#content", ".content", "#main", ".main")

MIN_USEFUL_CHARS = 180


def clean_html(html: str, url: str, role: str = "other", via: str = "http") -> PageContent:
    """Turn raw HTML into a :class:`PageContent` with markdown + structured facts."""
    if not html or not html.strip():
        return PageContent(url=url, role=role, via=via)  # type: ignore[arg-type]

    soup = BeautifulSoup(html, "lxml")

    title = _meta(soup, "og:title") or (soup.title.get_text(strip=True) if soup.title else "")
    description = _meta(soup, "og:description") or _meta(soup, "description")
    jsonld = _extract_jsonld(soup)

    for tag in soup.find_all(JUNK_TAGS):
        tag.decompose()
    for selector in BOILERPLATE_SELECTORS:
        try:
            for node in soup.select(selector):
                node.decompose()
        except Exception:  # noqa: BLE001 - exotic selectors on broken markup
            continue

    markdown = _trafilatura_markdown(str(soup), url)
    if len(normalize_markdown_spacing(markdown)) < MIN_USEFUL_CHARS:
        fallback = _density_extract(soup)
        if len(fallback) > len(normalize_markdown_spacing(markdown)):
            markdown = fallback

    return PageContent(
        url=url,
        title=normalize_markdown_spacing(title)[:200],
        description=normalize_markdown_spacing(description)[:400],
        role=role,  # type: ignore[arg-type]
        markdown=clean_markdown(markdown),
        jsonld=jsonld,
        via=via,
    )


def _meta(soup: BeautifulSoup, key: str) -> str:
    node = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
    return (node.get("content") or "").strip() if node else ""


def _extract_jsonld(soup: BeautifulSoup) -> list[dict]:
    """Collect JSON-LD blocks, flattening ``@graph`` arrays."""
    blocks: list[dict] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text() or ""
        raw = raw.strip().removeprefix("<![CDATA[").removesuffix("]]>")
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # Some sites concatenate objects or leave trailing commas.
            match = re.search(r"\{.*\}", raw, re.S)
            if not match:
                continue
            try:
                data = json.loads(re.sub(r",\s*([}\]])", r"\1", match.group(0)))
            except json.JSONDecodeError:
                continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            if "@graph" in item and isinstance(item["@graph"], list):
                blocks.extend(g for g in item["@graph"] if isinstance(g, dict))
            else:
                blocks.append(item)
    return blocks[:20]


def _trafilatura_markdown(html: str, url: str) -> str:
    try:
        import trafilatura

        result = trafilatura.extract(
            html,
            url=url,
            output_format="markdown",
            include_links=True,
            include_tables=True,
            include_formatting=False,
            include_comments=False,
            favor_recall=True,
            deduplicate=True,
        )
        return result or ""
    except Exception as exc:  # noqa: BLE001 - never let extraction kill a run
        logger.debug("trafilatura failed on %s: %s", url, exc)
        return ""


def _density_extract(soup: BeautifulSoup) -> str:
    """Pick the container with the most text and the least link noise."""
    best_score = 0.0
    best_text = ""
    for node in soup.select("main, article, section, div"):
        text = node.get_text(" ", strip=True)
        length = len(text)
        if length < MIN_USEFUL_CHARS:
            continue
        link_text = sum(len(a.get_text(" ", strip=True)) for a in node.find_all("a"))
        score = length * (1.0 - min(link_text / max(length, 1), 0.9))
        if score > best_score:
            best_score, best_text = score, text
    if not best_text:
        body = soup.body or soup
        best_text = body.get_text("\n", strip=True)
    # Keep paragraph breaks so headings survive for the heuristic extractor.
    return best_text.replace("  ", " ")
