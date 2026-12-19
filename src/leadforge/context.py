"""Context assembly with a token budget.

Cleaned pages are laid out in priority order (homepage first, then team, about,
contact, pricing, everything else) and truncated so the prompt stays inside the
character budget. Returns the text plus simple accounting for the run report.
"""

from __future__ import annotations

import json

from leadforge.extraction.signals import SiteSignals, jsonld_org_hint
from leadforge.models import PageContent
from leadforge.tokens import count_tokens

ROLE_PRIORITY = {"homepage": 0, "team": 1, "about": 2, "contact": 3, "pricing": 4, "other": 5}


def order_pages(pages: list[PageContent]) -> list[PageContent]:
    return sorted(pages, key=lambda p: (ROLE_PRIORITY.get(p.role, 9), p.url))


def build_context(
    pages: list[PageContent],
    signals: SiteSignals,
    budget_chars: int = 28000,
    page_char_limit: int = 9000,
) -> tuple[str, int]:
    """Return ``(context_text, chars_used)`` within ``budget_chars``."""
    chunks: list[str] = []
    used = 0
    for page in order_pages(pages):
        remaining = budget_chars - used
        if remaining < 600:
            break
        body = page.markdown[: min(page_char_limit, remaining)]
        header = f"\n\n## SOURCE: {page.url}  [role={page.role}]\nTitle: {page.title or '(none)'}\n"
        block = header + body
        chunks.append(block)
        used += len(block)
    return "".join(chunks).strip(), used


def build_signals_block(signals: SiteSignals) -> str:
    """Compact, human-readable summary of deterministic signals for the prompt."""
    lines: list[str] = []
    if signals.role_emails:
        lines.append("role_emails: " + ", ".join(signals.role_emails[:12]))
    other_emails = [e for e in signals.emails if e not in signals.role_emails]
    if other_emails:
        lines.append("other_emails: " + ", ".join(other_emails[:12]))
    if signals.linkedin_company:
        lines.append("linkedin_company_urls: " + ", ".join(signals.linkedin_company[:5]))
    if signals.linkedin_people:
        lines.append(
            "linkedin_people_urls: "
            + ", ".join(u for urls in signals.linkedin_people.values() for u in urls)[:800]
        )
    if signals.phones:
        lines.append("phones: " + ", ".join(signals.phones[:5]))
    if signals.contact_pages:
        lines.append("contact_pages: " + ", ".join(signals.contact_pages[:3]))
    hint = jsonld_org_hint(signals.jsonld_orgs)
    if hint:
        lines.append("jsonld_org: " + json.dumps(hint, ensure_ascii=False)[:1200])
    return "\n".join(lines) if lines else "(none found)"


def context_tokens(context: str) -> int:
    return count_tokens(context)
