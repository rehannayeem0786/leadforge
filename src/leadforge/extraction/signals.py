"""Deterministic signals pulled from pages without an LLM.

These are cheap, high-precision facts (emails, LinkedIn URLs, phone numbers,
JSON-LD organisation data). They are passed to the LLM as *candidate facts* and
are also the backbone of the offline heuristic extractor.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from leadforge.models import PageContent

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}")

#: Vendor domains and placeholders that look like emails in markup but are not.
EMAIL_BLOCKLIST_DOMAINS = {
    "example.com",
    "example.org",
    "domain.com",
    "email.com",
    "sentry.io",
    "sentry-next.wixpress.com",
    "sentry.wixpress.com",
    "wixpress.com",
    "yourdomain.com",
    "company.com",
}

EMAIL_BLOCKLIST_LOCALPARTS = {"u003", "2x", "3x", "1x", "sentry_key", "your", "email", "name"}

ROLE_PREFIXES = {
    "contact",
    "hello",
    "hi",
    "info",
    "sales",
    "support",
    "help",
    "team",
    "press",
    "media",
    "careers",
    "jobs",
    "hr",
    "legal",
    "privacy",
    "security",
    "partners",
    "partnerships",
    "marketing",
    "billing",
    "admin",
    "office",
    "enquiries",
    "inquiries",
    "founders",
    "community",
    "developers",
    "api",
    "feedback",
    "abuse",
    "dpo",
}

LINKEDIN_RE = re.compile(
    r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/(company|in|school|showcase)/([A-Za-z0-9\-_%.]+)",
    re.I,
)
PHONE_RE = re.compile(
    r"(?<![\w.])(?:"
    r"\+\d{1,3}[\s.\-]?(?:\(\d{1,4}\)[\s.\-]?)?(?:\d{1,2}[\s.\-])?\d{3,4}[\s.\-]\d{3,4}(?:[\s.\-]\d{2,4})?"
    r"|(?:\(\d{1,4}\)[\s.\-]?)?(?:\d{1,2}[\s.\-])?\d{3,4}[\s.\-]\d{3,4}(?:[\s.\-]\d{2,4})?"
    r"|\+\d{10,15}"
    r")(?![\w.])"
)
TEL_LINK_RE = re.compile(r"tel:(\+?\d[\d\s.\-()]{7,18}\d)", re.IGNORECASE)

#: URLs are the main source of fake numbers (job-board UUIDs, tracking ids).
URL_RE = re.compile(r"https?://\S+|\bwww\.\S+", re.IGNORECASE)


@dataclass
class SiteSignals:
    emails: list[str] = field(default_factory=list)
    role_emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    linkedin_company: list[str] = field(default_factory=list)
    linkedin_people: dict[str, list[str]] = field(default_factory=dict)  # slug -> urls
    jsonld_orgs: list[dict] = field(default_factory=list)
    contact_pages: list[str] = field(default_factory=list)
    email_sources: dict[str, list[str]] = field(default_factory=dict)  # email -> pages


def extract_emails(text: str) -> list[str]:
    found: list[str] = []
    for raw in EMAIL_RE.findall(text or ""):
        email = raw.strip(".,;:()<>[]\"'").lower()
        if _email_ok(email) and email not in found:
            found.append(email)
    return found


def _email_ok(email: str) -> bool:
    local, _, domain = email.partition("@")
    if not local or not domain or "." not in domain:
        return False
    if domain in EMAIL_BLOCKLIST_DOMAINS or local in EMAIL_BLOCKLIST_LOCALPARTS:
        return False
    if any(domain.endswith("." + blocked) for blocked in EMAIL_BLOCKLIST_DOMAINS):
        return False
    # Image files and hashed asset names frequently look like emails.
    if re.search(r"\.(png|jpe?g|gif|svg|webp|css|js|woff2?)$", domain):
        return False
    return not (len(local) > 64 or local.isdigit())


def is_role_email(email: str) -> bool:
    local = email.split("@")[0]
    return local in ROLE_PREFIXES or local.split("+")[0] in ROLE_PREFIXES


def extract_linkedin(text: str) -> tuple[list[str], dict[str, list[str]]]:
    companies: list[str] = []
    people: dict[str, list[str]] = {}
    for kind, slug in LINKEDIN_RE.findall(text or ""):
        url = f"https://www.linkedin.com/{kind.lower()}/{slug.rstrip('/')}"
        if kind.lower() == "company":
            if url not in companies:
                companies.append(url)
        else:
            bucket = people.setdefault(slug.lower(), [])
            if url not in bucket:
                bucket.append(url)
    return companies, people


def extract_tel_links(text: str) -> list[str]:
    """Extract only explicit ``tel:`` URI phone numbers (safe on raw HTML/SVG)."""
    phones: list[str] = []
    for match in TEL_LINK_RE.finditer(text or ""):
        candidate = re.sub(r"\s+", " ", match.group(1).strip())
        if _plausible_phone(candidate) and candidate not in phones:
            phones.append(candidate)
    return phones[:5]


def extract_phones(text: str) -> list[str]:
    phones: list[str] = extract_tel_links(text)
    cleaned = URL_RE.sub(" ", text or "")
    for match in PHONE_RE.finditer(cleaned):
        candidate = match.group(0).strip()
        if not _plausible_phone(candidate):
            continue
        normalised = re.sub(r"\s+", " ", candidate)
        if normalised not in phones:
            phones.append(normalised)
    return phones[:5]


def _plausible_phone(candidate: str) -> bool:
    """Reject digit runs that only *look* like a phone number.

    ``9898-4960-9931`` is a slice of an Ashby job URL, not a phone number: real
    numbers never use a 4-4-4 grouping. A single unformatted run is only
    trusted when it is written in international form (``+18444398274``).
    """
    groups = re.findall(r"\d+", candidate)
    digits = "".join(groups)
    if not 9 <= len(digits) <= 15:
        return False
    if not groups:
        return False
    if len(groups) == 1:
        return candidate.strip().startswith("+") and len(digits) >= 10
    if any(len(group) > 5 for group in groups):
        return False
    if len(groups) > 4:
        return False
    # Reject SVG/CSS coordinate pairs like "72.3621 157.091" and version/float triples
    # like "1.5179.1032" (real phone numbers do not mix dots with spaces around decimals
    # or start with a 1-digit major version followed by 4-4 dot segments).
    if "." in candidate and " " in candidate:
        return False
    if candidate.count(".") >= 2 and len(groups[0]) <= 2 and len(digits) < 10:
        return False
    if re.fullmatch(r"\d+\.\d{3,4}", candidate.strip()):
        return False
    return not (len(groups) == 3 and all(len(group) == 4 for group in groups))


def collect_signals(pages: list[PageContent], extra_html: str = "") -> SiteSignals:
    """Merge deterministic signals across all pages (and any raw HTML)."""
    signals = SiteSignals()
    email_counter: Counter[str] = Counter()

    for page in pages:
        for email in extract_emails(page.markdown):
            email_counter[email] += 1
            sources = signals.email_sources.setdefault(email, [])
            if page.url not in sources:
                sources.append(page.url)
        for phone in extract_phones(page.markdown):
            if phone not in signals.phones:
                signals.phones.append(phone)
        companies, people = extract_linkedin(page.markdown)
        for url in companies:
            if url not in signals.linkedin_company:
                signals.linkedin_company.append(url)
        for slug, urls in people.items():
            bucket = signals.linkedin_people.setdefault(slug, [])
            for url in urls:
                if url not in bucket:
                    bucket.append(url)
        path_segments = {seg.lower() for seg in page.url.split("?")[0].split("/")}
        if (
            page.role == "contact"
            or "contact" in path_segments
            or "contact-us" in path_segments
        ) and page.url not in signals.contact_pages:
            signals.contact_pages.append(page.url)
        signals.jsonld_orgs.extend(item for item in page.jsonld if _looks_like_org(item))

    if extra_html:
        # Mailto/tel links and attributes can be lost during markdown conversion.
        # Only read explicit tel: URIs from raw HTML so SVG path coordinates never match.
        for email in extract_emails(extra_html):
            email_counter.setdefault(email, 0)
        for phone in extract_tel_links(extra_html):
            if phone not in signals.phones:
                signals.phones.append(phone)
        companies, people = extract_linkedin(extra_html)
        for url in companies:
            if url not in signals.linkedin_company:
                signals.linkedin_company.append(url)
        for slug, urls in people.items():
            bucket = signals.linkedin_people.setdefault(slug, [])
            for url in urls:
                if url not in bucket:
                    bucket.append(url)

    # Role mailboxes first: those are the useful generic contact points.
    ordered = sorted(email_counter, key=lambda e: (not is_role_email(e), -email_counter[e], e))
    signals.emails = ordered
    signals.role_emails = [email for email in ordered if is_role_email(email)]
    return signals


def _looks_like_org(item: dict) -> bool:
    kind = item.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    wanted = {"organization", "corporation", "localbusiness", "website", "onlinestore"}
    return any(str(k).lower() in wanted for k in kinds)


def linkedin_for_name(name: str, signals: SiteSignals) -> str | None:
    """Match a person to a LinkedIn slug found on the site, using name tokens."""
    tokens = [t for t in re.split(r"[^a-z]+", name.lower()) if len(t) > 2]
    if not tokens:
        return None
    best: tuple[int, str] | None = None
    for slug, urls in signals.linkedin_people.items():
        slug_norm = slug.replace("-", "")
        hits = sum(1 for token in tokens if token in slug_norm)
        if hits >= 2 and (best is None or hits > best[0]):
            best = (hits, urls[0])
    return best[1] if best else None


def jsonld_org_hint(orgs: list[dict]) -> dict:
    """Flatten the most useful JSON-LD organisation fields into a small dict."""
    hint: dict = {}
    for org in orgs:
        for key in (
            "name",
            "legalName",
            "description",
            "numberOfEmployees",
            "foundingDate",
            "sameAs",
        ):
            if key in org and key not in hint:
                value = org[key]
                if key == "numberOfEmployees" and isinstance(value, dict):
                    value = value.get("value") or value.get("minValue")
                if key == "sameAs" and isinstance(value, list):
                    value = [v for v in value if isinstance(v, str)]
                if value:
                    hint[key] = value
        address = org.get("address")
        if isinstance(address, dict) and "address" not in hint:
            parts = [
                address.get("addressLocality"),
                address.get("addressRegion"),
                address.get("addressCountry"),
            ]
            joined = ", ".join(str(p) for p in parts if p)
            if joined:
                hint["address"] = joined
    return hint
