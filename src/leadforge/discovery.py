"""Link discovery and ranking.

Starting from the homepage HTML, this module collects same-site links, scores
them against a small keyword model of "pages that contain lead data", and
returns the best candidates (plus any relevant URLs found in sitemap.xml).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urldefrag, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from leadforge.models import PageRole

MULTI_PART_TLDS = {"co.uk", "org.uk", "co.in", "com.au", "co.jp", "com.br", "co.nz"}

SKIP_EXTENSIONS = (
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".zip",
    ".gz",
    ".css",
    ".js",
    ".xml",
    ".json",
    ".txt",
    ".mp4",
    ".mp3",
    ".woff",
    ".woff2",
    ".exe",
)

#: (regex on path, weight, role)
PATH_RULES: list[tuple[str, float, PageRole]] = [
    (
        r"/(about|about-us|aboutus|company|who-we-are|our-story|our-company|mission)(?:/|$)",
        10.0,
        "about",
    ),
    (
        r"/(team|our-team|leadership|leaders|people|founders|management|executives|our-people)(?:/|$)",
        12.0,
        "team",
    ),
    (r"/(contact|contact-us|contactus|get-in-touch|reach-us)(?:/|$)", 9.0, "contact"),
    (r"/(pricing|plans|packages)(?:/|$)", 7.0, "pricing"),
    (r"/(customers|case-studies|use-cases)(?:/|$)", 3.0, "other"),
    (r"/(careers|jobs|join-us|work-with-us)(?:/|$)", 2.0, "other"),
]

NEGATIVE_PATTERNS = (
    r"/(blog|news|press|press-release|articles|resources|library|guides|learn|academy)\b",
    r"/(legal|privacy|terms|tos|dpa|subprocessors|cookies?|gdpr|security|trust|compliance)\b",
    r"/(login|signin|sign-in|signup|sign-up|register|auth|oauth|dashboard|app|console)\b",
    r"/(docs?|documentation|api-reference|reference|changelog|releases?|download)\b",
    r"/(community|forum|events?|webinars?|partners?|integrations?|marketplace|templates?)\b",
    r"/(status|sitemap|rss|feed|search|tags?|categories|topics)\b",
    r"/(support|help-center|helpdesk|kb)\b",
    r"/([\w-]+)/(blog|docs|tutorials?|examples?)\b",
    r"/(custom-agents|solutions|features|products)/.*(contact|agent|update)",
    # User-generated workspaces look like team pages to a path regex: Postman's
    # /adyendev/adyen-apis/collection/... contains "team-workspace" in the path.
    r"/(collections?|workspaces?|team-workspace|environments?|monitors?)/",
    r"/(users?|orgs?|organizations?)/[\w-]+/",
)

ANCHOR_RULES: list[tuple[str, float]] = [
    (r"\babout( us)?\b", 5.0),
    (r"\b(our )?team\b", 6.0),
    (r"\bleadership\b", 6.0),
    (r"\bfounders?\b", 5.0),
    (r"\b(our )?people\b", 5.0),
    (r"\bcompany\b", 4.0),
    (r"\bwho we are\b", 5.0),
    (r"\bcontact( us)?\b", 5.0),
    (r"\bpricing\b", 4.0),
    (r"\bcareers?\b|\bjobs\b", 1.0),
]


@dataclass(slots=True)
class Candidate:
    url: str
    role: PageRole
    score: float
    source: str = "homepage"  # homepage | sitemap | probe
    anchor: str = ""

    @property
    def path(self) -> str:
        return urlsplit(self.url).path or "/"


def registered_domain(host: str) -> str:
    """Best-effort eTLD+1 without pulling in a suffix-list dependency."""
    host = host.lower().split(":")[0]
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in MULTI_PART_TLDS:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def same_site(url: str, home_url: str) -> bool:
    try:
        return registered_domain(urlsplit(url).hostname or "") == registered_domain(
            urlsplit(home_url).hostname or ""
        )
    except ValueError:
        return False


def normalize_url(url: str, keep_query: bool = False) -> str:
    """Lower-case scheme/host, drop fragments and duplicate slashes."""
    url, _ = urldefrag(url.strip())
    parts = urlsplit(url)
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query = parts.query if keep_query else ""
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def extract_links(html: str, base_url: str) -> list[tuple[str, str]]:
    """Return ``(absolute_url, anchor_text)`` for every href on the page."""
    if not html:
        return []
    soup = BeautifulSoup(html, "lxml")
    links: list[tuple[str, str]] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
            continue
        absolute = urljoin(base_url, href)
        if not absolute.lower().startswith(("http://", "https://")):
            continue
        text = " ".join(anchor.get_text(" ", strip=True).split())[:80]
        links.append((absolute, text))
    return links


def score_url(url: str, anchor: str = "") -> tuple[float, PageRole] | None:
    """Score a URL. Returns ``None`` when the page is clearly not useful."""
    parts = urlsplit(url)
    path = (parts.path or "/").lower()
    if path.endswith(SKIP_EXTENSIONS):
        return None
    for pattern in NEGATIVE_PATTERNS:
        if re.search(pattern, path):
            return None

    score = 0.0
    role: PageRole = "other"
    for pattern, weight, candidate_role in PATH_RULES:
        if re.search(pattern, path) and weight > score:
            score, role = weight, candidate_role
    if anchor:
        anchor_lower = anchor.lower()
        for pattern, weight in ANCHOR_RULES:
            if re.search(pattern, anchor_lower):
                score += weight
    if score <= 0:
        return None
    depth = max(0, len([p for p in path.split("/") if p]) - 1)
    score -= depth * 1.5
    if parts.query:
        score -= 1.0
    return round(score, 2), role


def rank_candidates(
    links: list[tuple[str, str]],
    home_url: str,
    exclude: set[str] | None = None,
) -> list[Candidate]:
    """Deduplicate, filter to the same site, and rank by score."""
    excluded = exclude or set()
    best: dict[str, Candidate] = {}
    for raw_url, anchor in links:
        if not same_site(raw_url, home_url):
            continue
        url = normalize_url(raw_url)
        if url in excluded:
            continue
        scored = score_url(url, anchor)
        if scored is None:
            continue
        score, role = scored
        existing = best.get(url)
        if existing is None or score > existing.score:
            best[url] = Candidate(url=url, role=role, score=score, anchor=anchor)
    return sorted(best.values(), key=lambda c: (-c.score, c.url))


def candidates_from_sitemap(urls: list[str], home_url: str, exclude: set[str]) -> list[Candidate]:
    """Keep only sitemap URLs that look like about/team/contact/pricing pages."""
    found: dict[str, Candidate] = {}
    for raw in urls:
        if not same_site(raw, home_url):
            continue
        url = normalize_url(raw)
        if url in exclude or url in found:
            continue
        scored = score_url(url)
        if scored is None:
            continue
        score, role = scored
        # Sitemap entries come without anchor text, so rank them a bit lower.
        found[url] = Candidate(url=url, role=role, score=score - 2.0, source="sitemap")
    return sorted(found.values(), key=lambda c: (-c.score, c.url))


#: Well-known paths the agent probes during the gap-fill step.
PROBE_PATHS: list[tuple[str, PageRole, float]] = [
    ("/about", "about", 10.0),
    ("/team", "team", 12.0),
    ("/leadership", "team", 12.0),
    ("/our-team", "team", 11.0),
    ("/company", "about", 10.0),
    ("/contact", "contact", 9.0),
    ("/pricing", "pricing", 7.0),
    ("/about-us", "about", 9.0),
    ("/careers", "other", 2.0),
]


def probe_candidates(home_url: str, exclude: set[str]) -> list[Candidate]:
    """Build probe candidates for the gap-fill step, skipping visited URLs."""
    parts = urlsplit(home_url)
    base = f"{parts.scheme}://{parts.netloc}"
    out: list[Candidate] = []
    for path, role, score in PROBE_PATHS:
        url = normalize_url(base + path)
        if url not in exclude:
            out.append(Candidate(url=url, role=role, score=score, source="probe"))
    return out
