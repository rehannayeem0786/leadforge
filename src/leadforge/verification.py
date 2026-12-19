"""Grounding checks: does every claim trace back to the pages we actually read?

The LLM is allowed to phrase things, but the facts it cites must exist in the
fetched text. This module verifies evidence quotes, drops contacts that do not
appear anywhere on the site, and turns the per-field checks into one confidence
score with a visible breakdown.
"""

from __future__ import annotations

import json
import re

from leadforge.extraction.signals import EMAIL_RE, SiteSignals
from leadforge.extraction.text import normalize_text
from leadforge.models import ContactPoints, Evidence, Leader, LeaderDraft, LLMDraft, PageContent

#: Weights of the confidence score; they sum to 1.0.
FIELD_WEIGHTS: dict[str, float] = {
    "overview": 0.20,
    "target_audience": 0.15,
    "industry": 0.08,
    "business_model": 0.07,
    "hq_location": 0.08,
    "contacts": 0.12,
    "leadership": 0.15,
    "linkedin_company_url": 0.05,
    "evidence_verified": 0.10,
}

PHONE_DIGITS_RE = re.compile(r"\D")


def _norm(text: str) -> str:
    """Normalise for substring comparison: lower-case, single spaces, ascii dashes."""
    return re.sub(r"\s+", " ", normalize_text(text or "")).strip()


def build_haystack(pages: list[PageContent]) -> str:
    """All searchable text (markdown + metadata + JSON-LD) as one normalised string."""
    parts: list[str] = []
    for page in pages:
        parts.extend([page.title, page.description, page.markdown])
        if page.jsonld:
            parts.append(json.dumps(page.jsonld, ensure_ascii=False))
    return _norm(" \n ".join(parts))


def quote_in_text(quote: str, haystack: str) -> bool:
    """True when ``quote`` appears verbatim (modulo whitespace/case/quotes)."""
    needle = _norm(quote).rstrip(". ")
    if len(needle) < 8:
        return False
    return needle in haystack


def verify_evidence(
    evidence: list[Evidence],
    haystack: str,
    pages: list[PageContent] | None = None,
) -> list[Evidence]:
    """Return a copy of ``evidence`` with the ``verified`` flag set.

    When ``pages`` is given, each URL is also reconciled with what we actually
    fetched: a doubled scheme (``httpshttps://…``) is repaired, and a verified
    quote that the model attributed to an unknown URL is re-attributed to the
    page that really contains it.
    """
    checked: list[Evidence] = []
    for item in evidence:
        verified = quote_in_text(item.quote, haystack)
        url = item.url
        if pages is not None:
            url = _resolve_url(item.url, pages, item.quote) if verified else _clean_url(item.url)
        checked.append(Evidence(url=url, quote=item.quote, verified=verified))
    return checked


def _clean_url(url: str) -> str:
    """Strip whitespace, doubled schemes and a trailing slash."""
    value = (url or "").strip().rstrip("/")
    return re.sub(r"^(?:https?)+://", "https://", value, flags=re.IGNORECASE)


def _resolve_url(url: str, pages: list[PageContent], quote: str) -> str:
    """Map an evidence URL onto a page we actually read."""
    cleaned = _clean_url(url)
    known = {_clean_url(page.url): page.url for page in pages}
    if cleaned in known:
        return known[cleaned]
    needle = _norm(quote).rstrip(". ")
    if len(needle) >= 8:
        for page in pages:
            if needle in _norm(page.markdown):
                return page.url
        # The quote may only exist in metadata or JSON-LD.
        for page in pages:
            meta = _norm(
                " ".join(
                    [page.title, page.description, json.dumps(page.jsonld, ensure_ascii=False)]
                )
            )
            if needle in meta:
                return page.url
    return ""


# ------------------------------------------------------------------ contacts
def clean_contacts(
    draft: LLMDraft,
    signals: SiteSignals,
    haystack: str,
    warnings: list[str],
) -> ContactPoints:
    """Keep only contacts that literally occur on the fetched pages."""
    known_emails = set(signals.emails)
    emails: list[str] = []
    for raw in draft.emails:
        email = (raw or "").strip().strip(".,;:<>()[]").lower()
        if not email or not EMAIL_RE.fullmatch(email):
            continue
        if email in known_emails or email in haystack:
            if email not in emails:
                emails.append(email)
        else:
            warnings.append(f"dropped unverified email: {raw}")

    digits_blob = PHONE_DIGITS_RE.sub("", haystack)
    phones: list[str] = []
    for raw in [*draft.phone_numbers, *signals.phones]:
        digits = PHONE_DIGITS_RE.sub("", raw or "")
        if not 9 <= len(digits) <= 15:
            continue
        if digits in digits_blob or raw in signals.phones:
            if not any(PHONE_DIGITS_RE.sub("", existing) == digits for existing in phones):
                phones.append(raw.strip())
        else:
            warnings.append(f"dropped unverified phone number: {raw}")

    linkedin = (draft.linkedin_company_url or "").strip().rstrip("/") or None
    if linkedin and not (linkedin.lower() in haystack or linkedin in signals.linkedin_company):
        warnings.append(f"dropped unverified LinkedIn URL: {linkedin}")
        linkedin = None

    return ContactPoints(
        emails=emails,
        role_emails=[email for email in emails if email in signals.role_emails],
        phone_numbers=phones[:3],
        linkedin_company_url=linkedin,
        contact_page=signals.contact_pages[0] if signals.contact_pages else None,
    )


# ----------------------------------------------------------------- leadership
#: Matches roles that name someone else's company first, e.g. "PagerDuty Cofounder".
FOREIGN_FOUNDER = re.compile(
    r"^([A-Za-z][\w&.]*)\s+(?:co-?founder|founder|ceo|cto|coo|cfo|president)\b",
    re.IGNORECASE,
)

#: Characters that close a quoted customer blurb in cleaned markdown.
QUOTE_CLOSERS = ('"', "\u201d", "\u00bb", "\u300d")

#: A link to a customer story right after the name marks a testimonial credit.
CASE_STUDY_LINK = re.compile(
    r"\]\([^)]*/(?:customers?|case-stud(?:y|ies)|stories|testimonials?)/", re.IGNORECASE
)

#: How far around a name we look for those giveaway markers.
TESTIMONIAL_WINDOW = 300


def is_foreign_founder(role: str, company_name: str | None) -> bool:
    """True when the role credits a *different* company (an investor, an advisor).

    ``supabase.com/company`` lists backers as "Guillermo Rauch - Vercel Founder";
    those people are evidence of funding, not of this company's leadership.
    """
    if not company_name:
        return False
    match = FOREIGN_FOUNDER.match(role.strip())
    if not match:
        return False
    org = match.group(1).lower()
    if org in {"co", "cofounder", "founder", "former", "ex", "the"}:
        return False
    return org not in company_name.lower()


def is_testimonial(pages: list[PageContent], name: str) -> bool:
    """True when ``name`` reads like the *attribution of a customer quote*.

    Homepages and sales pages print social proof as ``"<quote>" — Name, Title``
    and case-study cards as ``Name / Title [Read the story]``. The title is
    genuine but it belongs to the customer, not to the company we are profiling
    (``Jason Mitura, VP of Software Development`` at Vapi, ``Jakob Steinn,
    Co-founder`` on Supabase's sales page). A name that sits under a markdown
    heading is treated as a bio block and kept.
    """
    if not name:
        return False
    for page in pages:
        text = page.markdown or ""
        start = 0
        while True:
            index = text.find(name, start)
            if index < 0:
                break
            start = index + 1
            line_start = text.rfind("\n", 0, index) + 1
            line_end = text.find("\n", index)
            line = text[line_start : line_end if line_end > 0 else len(text)]
            if line.lstrip().startswith("#"):
                continue  # a heading is a bio block, not a quote attribution
            before = text[max(0, index - TESTIMONIAL_WINDOW) : index]
            after = text[index : index + TESTIMONIAL_WINDOW]
            if any(closer in before for closer in QUOTE_CLOSERS):
                return True
            if CASE_STUDY_LINK.search(after):
                return True
    return False


def role_near_name(haystack: str, name: str, role_tokens: list[str], window: int = 220) -> bool:
    """True when a role keyword sits within ``window`` chars of the person's name."""
    start = 0
    while True:
        index = haystack.find(name, start)
        if index < 0:
            return False
        chunk = haystack[max(0, index - window) : index + len(name) + window]
        if any(token in chunk for token in role_tokens):
            return True
        start = index + 1


def build_leaders(
    drafts: list[LeaderDraft],
    pages: list[PageContent],
    signals: SiteSignals,
    haystack: str,
    company_name: str | None = None,
) -> list[Leader]:
    """Attach provenance and a per-person confidence to each leader draft."""
    leaders: list[Leader] = []
    seen: set[str] = set()
    for draft in drafts:
        key = _norm(draft.name)
        if not key or key in seen:
            continue
        seen.add(key)

        quote = (draft.evidence_quote or "").strip()
        exact = quote_in_text(quote, haystack)
        name_ok = key in haystack
        role_tokens = [t for t in re.findall(r"[a-z]{4,}", _norm(draft.role))]
        if is_foreign_founder(draft.role or "", company_name):
            continue
        if is_testimonial(pages, draft.name.strip()):
            continue

        # A quote only counts when it is real *and* talks about this person or role;
        # otherwise a customer testimonial would "prove" that the customer is an exec.
        quote_norm = _norm(quote)
        surname = key.split()[-1] if key else ""
        quote_supports = exact and (
            (bool(surname) and surname in quote_norm)
            or any(token in quote_norm for token in role_tokens)
        )
        nearby = name_ok and role_near_name(haystack, key, role_tokens)
        if quote and not quote_supports and not nearby:
            continue
        verified = quote_supports or nearby

        source_url = next((page.url for page in pages if key in _norm(page.markdown)), None)
        linkedin = draft.linkedin_url or None
        if linkedin and linkedin.lower() not in haystack:
            linkedin = None
        if linkedin is None:
            tokens = key.split()[:2]
            if len(tokens) == 2:
                for slug, urls in signals.linkedin_people.items():
                    if urls and all(token in slug.replace("-", "") for token in tokens):
                        linkedin = urls[0]
                        break

        confidence = 0.45 + (0.25 if nearby else 0.0) + (0.15 if quote_supports else 0.0)
        if linkedin:
            confidence += 0.1
        leaders.append(
            Leader(
                name=draft.name.strip(),
                role=(draft.role or "").strip(),
                linkedin_url=linkedin,
                evidence_quote=quote[:200],
                source_url=source_url,
                evidence=Evidence(url=source_url or "", quote=quote[:200], verified=verified),
                confidence=round(min(confidence, 0.98), 2),
                linkedin_source="website" if linkedin else None,
            )
        )
    return leaders


# ----------------------------------------------------------------- confidence
def score_confidence(
    draft: LLMDraft,
    contacts: ContactPoints,
    leaders: list[Leader],
    evidence: list[Evidence],
    self_confidence: float,
) -> tuple[float, dict[str, float]]:
    """Combine field presence, self-confidence and grounding into one score."""
    trust = max(0.05, min(1.0, self_confidence))
    verified = sum(1 for item in evidence if item.verified)
    ratio = verified / len(evidence) if evidence else 0.0
    leader_score = (
        min(1.0, len(leaders) / 3.0) * (sum(leader.confidence for leader in leaders) / len(leaders))
        if leaders
        else 0.0
    )
    contact_score = 0.0
    if contacts.emails:
        contact_score = 1.0
    elif contacts.phone_numbers:
        contact_score = 0.6
    elif contacts.contact_page:
        contact_score = 0.25

    raw = {
        "overview": FIELD_WEIGHTS["overview"] * (trust if draft.overview else 0.0),
        "target_audience": FIELD_WEIGHTS["target_audience"]
        * (trust if draft.target_audience else 0.0),
        "industry": FIELD_WEIGHTS["industry"] * (trust if draft.industry else 0.0),
        "business_model": FIELD_WEIGHTS["business_model"]
        * (trust if draft.business_model else 0.0),
        "hq_location": FIELD_WEIGHTS["hq_location"] * (trust if draft.hq_location else 0.0),
        "contacts": FIELD_WEIGHTS["contacts"] * contact_score,
        "leadership": FIELD_WEIGHTS["leadership"] * leader_score,
        "linkedin_company_url": FIELD_WEIGHTS["linkedin_company_url"]
        * (1.0 if contacts.linkedin_company_url else 0.0),
        "evidence_verified": FIELD_WEIGHTS["evidence_verified"] * ratio,
    }
    breakdown = {name: round(value, 3) for name, value in raw.items() if value > 0}
    return round(sum(raw.values()), 3), breakdown
