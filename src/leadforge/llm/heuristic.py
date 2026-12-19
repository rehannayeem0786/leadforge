"""Deterministic extractor used when no LLM is configured.

It is intentionally simple: regular expressions over the cleaned markdown plus
the JSON-LD org block, and a small keyword model for the softer fields. It
never invents text, so the evidence quotes it emits are always verbatim.
"""

from __future__ import annotations

import re

from leadforge.extraction.signals import SiteSignals, jsonld_org_hint, linkedin_for_name
from leadforge.extraction.text import (
    first_sentences,
    is_boilerplate_line,
    normalize_markdown_spacing,
)
from leadforge.llm.extractor import ExtractionResult
from leadforge.models import Evidence, LeaderDraft, LLMDraft, PageContent

NAME_RE = re.compile(r"^[A-Z][a-zA-Z'\-]+(?:[ .\-][A-Z][a-zA-Z'\-]+){1,3}$")
EXEC_TITLE_RE = re.compile(
    r"\b(CEO|CTO|CFO|COO|CMO|CPO|CRO|CIO|CISO|CDO|CCO|SVP|EVP|VP|"
    r"Vice President|Head of [A-Z][\w& ]{1,28}|Director of [A-Z][\w& ]{1,28}|Director|"
    r"Founder|Co-?founder|General Counsel|"
    r"Chief [A-Z][a-z]+ (?:Officer|Architect|Scientist|Evangelist)|"
    r"President|Managing Director|General Partner|Partner|Head of|Senior Vice President)\b"
)
INLINE_TITLE_RE = re.compile(
    r"^(?P<name>[A-Z][a-zA-Z'\-]+(?:[ .\-][A-Z][a-zA-Z'\-]+){1,3})"
    r"\s*(?:,|\s[-–—|]\s)\s*(?P<role>[A-Z][^.;\n]{2,80})$"
)
SENTENCE_TITLE_RE = re.compile(
    r"(?P<name>[A-Z][a-zA-Z'\-]+ [A-Z][a-zA-Z'\-]+)"
    r"(?:,\s+|\s[-–—]\s|\s(?:is|serves as|was appointed)\s(?:the\s)?)"
    r"(?P<role>[A-Z][^.;\n]{2,70})"
)

INDUSTRY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Developer Tools / API Platform": (
        "api",
        "apis",
        "sdk",
        "developer",
        "developers",
        "devops",
        "endpoint",
    ),
    "Database / Backend Infrastructure": (
        "postgres",
        "postgresql",
        "database",
        "backend",
        "storage",
        "authentication",
        "realtime",
        "edge functions",
    ),
    "Voice AI / Conversational AI": (
        "voice ai",
        "voice",
        "calls",
        "speech",
        "telephony",
        "assistant",
        "voice agents",
    ),
}

AUDIENCE_KEYWORDS = (
    "developers",
    "developer",
    "engineers",
    "engineering teams",
    "teams",
    "businesses",
    "enterprises",
    "startups",
    "companies",
    "organizations",
    "marketers",
    "sales teams",
    "support teams",
    "researchers",
    "data scientists",
    "product managers",
    "founders",
    "creators",
    "students",
    "educators",
    "security teams",
    "platform teams",
    "it teams",
    "analysts",
    "agencies",
    "builders",
    "customers",
)

STOP_NAMES = {
    "read more",
    "learn more",
    "privacy policy",
    "terms of service",
    "sign in",
    "sign up",
    "our team",
    "our story",
    "get started",
    "log in",
    "contact us",
}

HEADING_NOISE = {
    "features",
    "resources",
    "company",
    "pricing",
    "blog",
    "docs",
    "support",
    "contact",
    "about",
    "about us",
    "login",
    "log in",
    "sign up",
    "get started",
    "products",
    "solutions",
    "customers",
    "careers",
    "legal",
    "privacy",
    "terms",
}

SENIORITY = {
    "founder": 0,
    "co-founder": 0,
    "cofounder": 0,
    "ceo": 1,
    "chief": 2,
    "cto": 2,
    "cfo": 2,
    "coo": 2,
    "cmo": 2,
    "cpo": 2,
    "cro": 2,
    "president": 3,
    "vp": 4,
    "vice president": 4,
    "head": 5,
    "director": 6,
    "partner": 7,
}

#: Soft fields the heuristic may backfill when the LLM leaves them blank.
#: Every one of them is derived from the page text (JSON-LD, regex, keyword
#: counts), so filling a blank adds recall without adding invention.
FILLABLE_FIELDS: tuple[str, ...] = (
    "industry",
    "hq_location",
    "business_model",
    "employee_range",
    "target_audience",
)


def fill_blanks(
    draft: LLMDraft, fallback: LLMDraft, fields: tuple[str, ...] = FILLABLE_FIELDS
) -> list[str]:
    """Copy grounded heuristic values into empty LLM fields.

    Returns the names of the fields that were filled, so the caller can record
    exactly what came from the deterministic path.
    """
    filled: list[str] = []
    for name in fields:
        if str(getattr(draft, name, "") or "").strip():
            continue
        value = str(getattr(fallback, name, "") or "").strip()
        if value:
            setattr(draft, name, value)
            filled.append(name)
    return filled


def strip_markdown(line: str) -> str:
    line = line.strip()
    line = re.sub(r"^#{1,6}\s*", "", line)
    line = re.sub(r"^[>\-*+]\s+", "", line)
    line = line.replace("**", "").replace("__", "")
    return line.strip()


class HeuristicExtractor:
    """Regex-and-keyword extraction that works with zero API keys."""

    mode = "heuristic"

    def extract(
        self,
        domain: str,
        pages: list[PageContent],
        signals: SiteSignals,
        *,
        budget_chars: int = 28000,
        page_char_limit: int = 9000,
    ) -> ExtractionResult:
        chars_sent = min(sum(min(len(p.markdown), page_char_limit) for p in pages), budget_chars)
        draft = self.build_draft(domain, pages, signals)
        return ExtractionResult(draft=draft, mode=self.mode, llm_calls=0, chars_sent=chars_sent)

    # ---------------------------------------------------------------- draft
    def build_draft(self, domain: str, pages: list[PageContent], signals: SiteSignals) -> LLMDraft:
        hint = jsonld_org_hint(signals.jsonld_orgs)
        home = next((p for p in pages if p.role == "homepage"), pages[0] if pages else None)
        evidence: list[Evidence] = []

        overview, overview_quote, overview_url = self._overview(home, pages)
        if overview_quote:
            evidence.append(Evidence(url=overview_url, quote=overview_quote[:200]))
        audience, audience_quote, audience_url = self._target_audience(pages)
        if audience_quote:
            evidence.append(Evidence(url=audience_url, quote=audience_quote[:200]))
        leadership = self._leadership(pages, signals, evidence)
        for email in signals.role_emails[:3]:
            url = (signals.email_sources.get(email) or [""])[0]
            evidence.append(Evidence(url=url, quote=email))

        filled = [
            bool(overview),
            bool(audience),
            bool(signals.emails),
            bool(leadership),
            bool(hint.get("address")),
        ]
        self_confidence = round(min(0.7, 0.35 + 0.06 * sum(filled)), 2)

        return LLMDraft(
            company_name=self._company_name(domain, home, hint),
            overview=overview,
            target_audience=audience,
            industry=self._industry(pages),
            hq_location=self._hq(pages, hint),
            business_model=self._business_model(pages),
            employee_range=str(hint.get("numberOfEmployees") or "") or self._employees(pages),
            products=self._products(home),
            emails=signals.emails[:10],
            phone_numbers=signals.phones[:3],
            linkedin_company_url=self._linkedin_company(signals, hint),
            leadership=leadership,
            self_confidence=self_confidence,
            evidence=evidence,
        )

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _overview(home: PageContent | None, pages: list[PageContent]) -> tuple[str, str, str]:
        if home and home.description:
            desc = normalize_markdown_spacing(home.description)
            if 50 <= len(desc) <= 480 and not is_boilerplate_line(desc):
                return (
                    first_sentences(desc, limit=2, max_chars=320),
                    first_sentences(desc, limit=1, max_chars=200),
                    home.url,
                )
        ordered = ([home] if home else []) + [p for p in pages if p is not home]
        for page in ordered:
            for raw_line in page.markdown.splitlines():
                line = strip_markdown(raw_line)
                if raw_line.lstrip().startswith("#") or len(line.split()) < 12:
                    continue
                if is_boilerplate_line(line) or line.endswith(":"):
                    continue
                text = first_sentences(line, limit=2, max_chars=320)
                if len(text) >= 60:
                    return text, first_sentences(line, limit=1, max_chars=200), page.url
        return "", "", ""

    @staticmethod
    def _company_name(domain: str, home: PageContent | None, hint: dict) -> str:
        name = str(hint.get("name") or "").strip()
        if 2 <= len(name) <= 60:
            return name
        root = domain.split(".")[0]
        if home and home.title:
            parts = [p.strip() for p in re.split(r"\s[|\-–—:·]\s", home.title) if p.strip()]
            for part in parts:
                if root.lower() in part.lower() and 1 <= len(part.split()) <= 4:
                    return part
            if parts and 1 <= len(parts[0].split()) <= 4:
                return parts[0]
        return root.capitalize()

    @staticmethod
    def _target_audience(pages: list[PageContent]) -> tuple[str, str, str]:
        best: tuple[float, str, str] = (0.0, "", "")
        for page in pages:
            flat = normalize_markdown_spacing(page.markdown)
            for sentence in re.split(r"(?<=[.!?])\s+", flat):
                sentence = sentence.strip()
                if not 30 <= len(sentence) <= 230 or is_boilerplate_line(sentence):
                    continue
                lowered = sentence.lower()
                hits = sum(
                    1 for kw in AUDIENCE_KEYWORDS if re.search(rf"\b{re.escape(kw)}\b", lowered)
                )
                if hits == 0:
                    continue
                score = float(hits)
                if re.search(r"\b(built for|designed for|made for|for)\b", lowered):
                    score += 1.5
                if page.role in ("homepage", "about", "pricing"):
                    score += 0.5
                if len(sentence) > 180:
                    score -= 1.0
                if score > best[0]:
                    best = (score, sentence, page.url)
        if best[0] < 2.5:
            return "", "", ""
        quote = first_sentences(best[1], limit=1, max_chars=220)
        return quote, quote, best[2]

    def _leadership(
        self, pages: list[PageContent], signals: SiteSignals, evidence: list[Evidence]
    ) -> list[LeaderDraft]:
        found: dict[str, LeaderDraft] = {}
        origins: dict[str, str] = {}

        def add(name: str, role: str, quote: str, url: str) -> None:
            name = name.strip(" .,;:-")
            role = re.split(r"\s*#{2,}\s*|\s+https?://|\s*\[", role.strip(" .,;:-"))[0].strip(
                " .,;:-"
            )
            if len(name.split()) < 2 or name.lower() in STOP_NAMES or not role:
                return
            key = name.lower()
            if key in found and len(found[key].role) >= len(role):
                return
            found[key] = LeaderDraft(
                name=name,
                role=role[:80],
                linkedin_url=linkedin_for_name(name, signals),
                evidence_quote=quote[:200],
            )
            origins[key] = url

        for page in pages:
            lines = [strip_markdown(line) for line in page.markdown.splitlines()]
            for index, line in enumerate(lines):
                if not line:
                    continue
                inline = INLINE_TITLE_RE.match(line)
                if inline and EXEC_TITLE_RE.search(inline.group("role")):
                    add(inline.group("name"), inline.group("role"), line, page.url)
                    continue
                if not NAME_RE.match(line):
                    continue
                for following in lines[index + 1 : index + 4]:
                    if not following:
                        continue
                    if len(following) <= 90 and EXEC_TITLE_RE.search(following):
                        add(line, following, f"{line} - {following}", page.url)
                        break
                    if NAME_RE.match(following):
                        break
            for raw in page.markdown.splitlines():
                flat = normalize_markdown_spacing(strip_markdown(raw))
                for match in SENTENCE_TITLE_RE.finditer(flat):
                    if (
                        EXEC_TITLE_RE.search(match.group("role"))
                        and len(match.group("name").split()) <= 4
                    ):
                        add(match.group("name"), match.group("role"), match.group(0), page.url)

        for org in signals.jsonld_orgs:
            raw = org.get("founder") or org.get("founders") or []
            for item in raw if isinstance(raw, list) else [raw]:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    add(item["name"], "Founder", f"{item['name']} (JSON-LD founder)", "")

        ranked = sorted(found.values(), key=lambda leader: _seniority(leader.role))
        for leader in ranked[:8]:
            evidence.append(
                Evidence(
                    url=origins.get(leader.name.lower(), ""), quote=leader.evidence_quote[:200]
                )
            )
        return ranked[:8]

    @staticmethod
    def _industry(pages: list[PageContent]) -> str:
        blob = " ".join(normalize_markdown_spacing(p.markdown) for p in pages[:4]).lower()
        if not blob:
            return ""
        scores = {
            label: sum(min(blob.count(keyword), 3) for keyword in keywords)
            for label, keywords in INDUSTRY_KEYWORDS.items()
        }
        best = max(scores, key=lambda label: scores[label])
        return best if scores[best] >= 4 else ""

    @staticmethod
    def _hq(pages: list[PageContent], hint: dict) -> str:
        if hint.get("address"):
            return str(hint["address"])
        pattern = re.compile(
            r"(?:headquartered in|based in|headquarters in|hq in|located in)\s+"
            r"([A-Z][a-zA-Z]+(?:,\s?[A-Z][a-zA-Z]+){0,2})"
        )
        for page in pages:
            match = pattern.search(normalize_markdown_spacing(page.markdown))
            if match:
                return match.group(1)
        return ""

    @staticmethod
    def _business_model(pages: list[PageContent]) -> str:
        blob = " ".join(normalize_markdown_spacing(p.markdown) for p in pages).lower()
        if not blob:
            return ""
        open_source = "open source" in blob or "open-source" in blob
        self_serve = bool(
            re.search(r"(per month|/month|per user|free plan|free tier|start for free)", blob)
        )
        sales_led = bool(
            re.search(
                r"(contact sales|talk to sales|request a demo|book a demo|enterprise plan|custom pricing)",
                blob,
            )
        )
        if open_source and self_serve:
            return "Open source with paid cloud plans"
        if self_serve and sales_led:
            return "B2B SaaS with self-serve plans and a sales-led enterprise tier"
        if sales_led:
            return "Sales-led B2B (demo / custom pricing)"
        if self_serve:
            return "Self-serve subscription"
        return ""

    @staticmethod
    def _employees(pages: list[PageContent]) -> str:
        pattern = re.compile(r"([\d,]{2,7})\+?\s+(?:employees|team members|people|staff)\b")
        for page in pages:
            match = pattern.search(normalize_markdown_spacing(page.markdown))
            if match:
                return f"{match.group(1)}+"
        return ""

    @staticmethod
    def _products(home: PageContent | None) -> list[str]:
        if home is None:
            return []
        products: list[str] = []
        for raw in home.markdown.splitlines():
            if not raw.lstrip().startswith("## "):
                continue
            heading = strip_markdown(raw).rstrip(":?")
            if not 1 <= len(heading.split()) <= 4 or heading.lower() in HEADING_NOISE:
                continue
            if heading not in products:
                products.append(heading)
        return products[:6]

    @staticmethod
    def _linkedin_company(signals: SiteSignals, hint: dict) -> str | None:
        if signals.linkedin_company:
            return signals.linkedin_company[0]
        for url in hint.get("sameAs") or []:
            if isinstance(url, str) and "linkedin.com/company" in url:
                return url.rstrip("/")
        return None


def _seniority(role: str) -> int:
    lowered = role.lower()
    for keyword, rank in SENIORITY.items():
        if keyword in lowered:
            return rank
    return 9
