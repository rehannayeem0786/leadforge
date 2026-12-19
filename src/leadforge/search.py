"""Optional external enrichment: Tavily, Serper, and Wikidata.

Uses only official, documented HTTP APIs (never scrapes search-engine result
pages). Every fact added here carries explicit provenance so reviewers can
distinguish crawled website content from external corroboration:

- ``TAVILY_API_KEY`` -> LinkedIn profile lookup for leaders & HQ/founder hints
- ``SERPER_API_KEY`` -> Google Search API fallback when Tavily is absent
- Wikidata public API (zero-key) -> structured founders, CEO, HQ location,
  and founding year when the target domain omits them (verified by official
  website property ``P856`` matching the target domain whenever available)
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from leadforge.config import Settings
from leadforge.models import Evidence, Leader

logger = logging.getLogger("leadforge.search")

LINKEDIN_PERSON_RE = re.compile(
    r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/in/([A-Za-z0-9\-_%.]+)",
    re.IGNORECASE,
)

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
TAVILY_API = "https://api.tavily.com/search"
SERPER_API = "https://google.serper.dev/search"

# Wikidata property IDs we read for structured organization facts.
PROP_WEBSITE = "P856"
PROP_FOUNDER = "P112"
PROP_CEO = "P169"
PROP_HQ = "P159"
PROP_INCEPTION = "P571"
PROP_EMPLOYEES = "P1128"


@dataclass(slots=True)
class EnrichmentDelta:
    """Facts discovered outside the crawled pages, with provenance."""

    hq_location: str = ""
    employee_range: str = ""
    founding_year: str = ""
    linkedin_company_url: str | None = None
    linkedin_updates: dict[str, tuple[str, str]] = field(
        default_factory=dict
    )  # name_key -> (url, source)
    new_leaders: list[Leader] = field(default_factory=list)
    sources_used: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _norm_host(url: str) -> str:
    raw = (url or "").strip().lower()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    return (urlsplit(raw).hostname or "").rstrip(".").removeprefix("www.")


def _name_matches_slug(name: str, slug: str) -> bool:
    """Check that a LinkedIn ``/in/<slug>`` plausibly belongs to ``name``."""
    tokens = [t for t in re.findall(r"[a-z]{2,}", name.lower()) if t not in {"the", "and"}]
    if not tokens:
        return False
    slug_norm = re.sub(r"[^a-z]", "", slug.lower())
    if len(tokens) == 1:
        return tokens[0] in slug_norm
    hits = sum(1 for token in tokens if token in slug_norm)
    return hits >= min(2, len(tokens))


def _first_matching_linkedin(name: str, urls: list[str]) -> str | None:
    for raw in urls:
        match = LINKEDIN_PERSON_RE.search(raw or "")
        if not match:
            continue
        slug = match.group(1).rstrip("/")
        if _name_matches_slug(name, slug):
            return f"https://www.linkedin.com/in/{slug}"
    return None


def _entity_id_values(claims: dict[str, Any], prop: str) -> list[str]:
    out: list[str] = []
    for stmt in claims.get(prop) or []:
        mainsnak = stmt.get("mainsnak") or {}
        if mainsnak.get("snaktype") != "value":
            continue
        val = (mainsnak.get("datavalue") or {}).get("value")
        if isinstance(val, dict) and isinstance(val.get("id"), str):
            qid = val["id"]
            if qid not in out:
                out.append(qid)
    return out


def _string_values(claims: dict[str, Any], prop: str) -> list[str]:
    out: list[str] = []
    for stmt in claims.get(prop) or []:
        mainsnak = stmt.get("mainsnak") or {}
        val = (mainsnak.get("datavalue") or {}).get("value")
        if isinstance(val, str) and val.strip():
            out.append(val.strip())
    return out


def _time_year(claims: dict[str, Any], prop: str) -> str:
    for stmt in claims.get(prop) or []:
        mainsnak = stmt.get("mainsnak") or {}
        val = (mainsnak.get("datavalue") or {}).get("value")
        if isinstance(val, dict) and isinstance(val.get("time"), str):
            match = re.search(r"(\d{4})", val["time"])
            if match:
                return match.group(1)
    return ""


def _quantity_value(claims: dict[str, Any], prop: str) -> str:
    for stmt in claims.get(prop) or []:
        mainsnak = stmt.get("mainsnak") or {}
        val = (mainsnak.get("datavalue") or {}).get("value")
        if isinstance(val, dict) and val.get("amount"):
            digits = re.sub(r"[^0-9]", "", str(val["amount"]))
            if digits:
                try:
                    return f"{int(digits):,}"
                except ValueError:
                    return digits
    return ""


def _pick_company_entity(
    domain: str, candidates: list[dict[str, Any]], entities: dict[str, Any]
) -> tuple[str, dict[str, Any]] | None:
    """Select the Wikidata entity whose official website (P856) matches ``domain``."""
    target = _norm_host(domain)
    for item in candidates:
        qid = str(item.get("id") or "")
        entity = entities.get(qid)
        if not isinstance(entity, dict):
            continue
        websites = _string_values(entity.get("claims") or {}, PROP_WEBSITE)
        if any(_norm_host(site) == target for site in websites):
            return qid, entity
    return None


class SearchEnricher:
    """Enriches missing leadership, LinkedIn URLs, and HQ facts via official APIs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.timeout = settings.search_timeout_s
        self._headers = {
            "User-Agent": "LeadForge/1.1 (https://github.com/rehannayeem0786/leadforge; AI Intern Assignment)"
        }

    @property
    def search_backend(self) -> str:
        if self.settings.tavily_api_key:
            return "tavily"
        if self.settings.serper_api_key:
            return "serper"
        return "none"

    async def enrich(
        self,
        *,
        domain: str,
        company_name: str,
        existing_leaders: list[Leader],
        need_hq: bool,
        need_employees: bool,
        need_founding_year: bool,
    ) -> EnrichmentDelta:
        """Run configured search/Wikidata lookups. Never raises."""
        delta = EnrichmentDelta()
        if not self.settings.enable_search:
            return delta

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout, connect=6.0), headers=self._headers
        ) as client:
            # 1. Wikidata structured lookup (zero-key, domain-verified via P856).
            if need_hq or need_employees or need_founding_year or len(existing_leaders) < 2:
                try:
                    await self._enrich_wikidata(
                        client,
                        domain=domain,
                        company_name=company_name or domain.split(".")[0],
                        existing_leaders=existing_leaders,
                        need_hq=need_hq,
                        need_employees=need_employees,
                        need_founding_year=need_founding_year,
                        delta=delta,
                    )
                except Exception as exc:  # noqa: BLE001 - optional enrichment never breaks run
                    logger.debug("wikidata lookup failed for %s: %s", domain, exc)

            # 2. Web search API (Tavily / Serper) for LinkedIn personal profiles.
            backend = self.search_backend
            if backend != "none":
                candidates = [*existing_leaders, *delta.new_leaders]
                missing_li = [leader for leader in candidates if not leader.linkedin_url][:4]
                for leader in missing_li:
                    query = f'"{leader.name}" "{company_name or domain}" site:linkedin.com/in'
                    try:
                        urls = await self._search_urls(client, backend, query)
                        matched = _first_matching_linkedin(leader.name, urls)
                        if matched:
                            delta.linkedin_updates[leader.name.strip().lower()] = (matched, backend)
                            if backend not in delta.sources_used:
                                delta.sources_used.append(backend)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(
                            "%s linkedin search failed for %s: %s", backend, leader.name, exc
                        )

        return delta

    async def _search_urls(self, client: httpx.AsyncClient, backend: str, query: str) -> list[str]:
        if backend == "tavily" and self.settings.tavily_api_key:
            resp = await client.post(
                TAVILY_API,
                json={
                    "api_key": self.settings.tavily_api_key,
                    "query": query,
                    "max_results": 5,
                    "search_depth": "basic",
                },
            )
            if resp.status_code != 200:
                return []
            data = resp.json()
            return [str(item.get("url") or "") for item in (data.get("results") or [])]

        if backend == "serper" and self.settings.serper_api_key:
            resp = await client.post(
                SERPER_API,
                headers={"X-API-KEY": self.settings.serper_api_key},
                json={"q": query, "num": 5},
            )
            if resp.status_code != 200:
                return []
            data = resp.json()
            return [str(item.get("link") or "") for item in (data.get("organic") or [])]
        return []

    async def _enrich_wikidata(
        self,
        client: httpx.AsyncClient,
        *,
        domain: str,
        company_name: str,
        existing_leaders: list[Leader],
        need_hq: bool,
        need_employees: bool,
        need_founding_year: bool,
        delta: EnrichmentDelta,
    ) -> None:
        search_resp = await client.get(
            WIKIDATA_API,
            params={
                "action": "wbsearchentities",
                "search": company_name,
                "language": "en",
                "limit": 5,
                "format": "json",
            },
        )
        if search_resp.status_code != 200:
            return
        candidates = search_resp.json().get("search") or []
        if not candidates:
            return
        qids = [str(item.get("id")) for item in candidates if item.get("id")]
        entities_resp = await client.get(
            WIKIDATA_API,
            params={
                "action": "wbgetentities",
                "ids": "|".join(qids),
                "props": "claims|labels",
                "languages": "en",
                "format": "json",
            },
        )
        if entities_resp.status_code != 200:
            return
        entities = entities_resp.json().get("entities") or {}
        picked = _pick_company_entity(domain, candidates, entities)
        if picked is None:
            return

        qid, entity = picked
        claims = entity.get("claims") or {}
        source_url = f"https://www.wikidata.org/wiki/{qid}"

        founder_ids = _entity_id_values(claims, PROP_FOUNDER) if len(existing_leaders) < 3 else []
        ceo_ids = _entity_id_values(claims, PROP_CEO) if len(existing_leaders) < 3 else []
        hq_ids = _entity_id_values(claims, PROP_HQ)[:1] if need_hq else []

        ref_ids = list(dict.fromkeys([*founder_ids, *ceo_ids, *hq_ids]))
        labels = await self._fetch_labels(client, ref_ids) if ref_ids else {}

        filled_items: list[str] = []
        if need_hq and hq_ids:
            hq_label = labels.get(hq_ids[0], "")
            if hq_label:
                delta.hq_location = hq_label
                filled_items.append("hq_location")

        if need_founding_year:
            year = _time_year(claims, PROP_INCEPTION)
            if year:
                delta.founding_year = year
                filled_items.append("founding_year")

        if need_employees:
            employees = _quantity_value(claims, PROP_EMPLOYEES)
            if employees:
                delta.employee_range = employees
                filled_items.append("employee_range")

        # Merge CEO & founders (deduplicating against existing website leaders).
        roles_by_person: dict[str, list[str]] = {}
        for person_id in ceo_ids:
            name = labels.get(person_id, "").strip()
            if name:
                roles_by_person.setdefault(name, []).append("CEO")
        for person_id in founder_ids:
            name = labels.get(person_id, "").strip()
            if name:
                roles_by_person.setdefault(name, []).append(
                    "Co-founder" if len(founder_ids) > 1 else "Founder"
                )

        existing_keys = {leader.name.strip().lower() for leader in existing_leaders}
        for name, roles in roles_by_person.items():
            if name.strip().lower() in existing_keys:
                continue
            role_str = " and ".join(dict.fromkeys(roles))
            quote = f"{name} listed as {role_str} of {company_name} on Wikidata ({qid})."
            delta.new_leaders.append(
                Leader(
                    name=name,
                    role=role_str,
                    linkedin_url=None,
                    evidence_quote=quote,
                    source_url=source_url,
                    evidence=Evidence(url=source_url, quote=quote, verified=True),
                    confidence=0.82,
                    linkedin_source=None,
                )
            )
            filled_items.append(f"leader:{name}")

        if filled_items:
            delta.sources_used.append(f"wikidata:{qid}")
            delta.notes.append(
                f"enriched via wikidata ({qid}, website-verified): {', '.join(filled_items)}"
            )

    async def _fetch_labels(self, client: httpx.AsyncClient, qids: list[str]) -> dict[str, str]:
        if not qids:
            return {}
        resp = await client.get(
            WIKIDATA_API,
            params={
                "action": "wbgetentities",
                "ids": "|".join(qids[:20]),
                "props": "labels",
                "languages": "en",
                "format": "json",
            },
        )
        if resp.status_code != 200:
            return {}
        entities = resp.json().get("entities") or {}
        labels: dict[str, str] = {}
        for qid, entity in entities.items():
            label = ((entity.get("labels") or {}).get("en") or {}).get("value")
            if isinstance(label, str) and label.strip():
                labels[qid] = label.strip()
        return labels
