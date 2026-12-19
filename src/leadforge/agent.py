"""The Enricher: the agent loop that turns a domain into a CompanyProfile.

Per domain the pipeline is:

    robots gate -> fetch homepage (browser, HTTP fallback, cache)
    -> discover about/team/contact/pricing links (+ sitemap)
    -> fetch candidates -> clean HTML to markdown + JSON-LD
    -> gap-fill probes (/team, /contact, ...) when a role is still missing
    -> deterministic signals -> LLM (or heuristic) extraction
    -> grounding checks -> confidence score -> CompanyProfile

Every stage is timed and recorded in ``profile.trace`` so the run is auditable.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from leadforge.config import Settings
from leadforge.context import order_pages
from leadforge.discovery import (
    Candidate,
    candidates_from_sitemap,
    extract_links,
    normalize_url,
    probe_candidates,
    rank_candidates,
)
from leadforge.extraction.cleaner import clean_html
from leadforge.extraction.signals import SiteSignals, collect_signals
from leadforge.fetching import BrowserFetcher, FetchResult, HttpFetcher, RobotsGate
from leadforge.fetching.cache import PageCache
from leadforge.fetching.sitemap import sitemap_urls
from leadforge.fixtures import load_fixture
from leadforge.llm.client import LLMClient, LLMError
from leadforge.llm.extractor import ExtractionResult, LLMExtractor
from leadforge.llm.heuristic import HeuristicExtractor, fill_blanks
from leadforge.models import (
    CompanyProfile,
    Leader,
    LLMDraft,
    Metrics,
    PageContent,
    PageRole,
    RunReport,
    SourcePage,
    TraceStep,
)
from leadforge.search import SearchEnricher
from leadforge.telemetry import CostLedger
from leadforge.tokens import count_tokens
from leadforge.verification import (
    build_haystack,
    build_leaders,
    clean_contacts,
    score_confidence,
    verify_evidence,
)

logger = logging.getLogger("leadforge.agent")

#: Smallest context budget worth retrying after a "request too large" rejection.
MIN_RETRY_BUDGET = 4000

#: Error fragments that mean "the prompt was too big for this tier", not a bug.
OVERSIZED_HINTS = (
    "413",
    "too large",
    "too many tokens",
    "context length",
    "tokens per minute",
    "reduce the length",
)


def _too_large(exc: LLMError) -> bool:
    text = str(exc).lower()
    return any(hint in text for hint in OVERSIZED_HINTS)


#: Pages we try to reach when the site's own navigation does not link them.
GAP_ROLES: tuple[PageRole, ...] = ("team", "contact", "about")


def normalize_domain(raw: str) -> str:
    """Accept ``postman.com``, ``www.postman.com`` or any URL and return the bare host."""
    value = (raw or "").strip().lower()
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    host = (urlsplit(value).hostname or "").rstrip(".")
    return host.removeprefix("www.")


class Enricher:
    """Owns the fetchers/LLM client for one run and enriches domains one by one."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        offline: bool = False,
        use_browser: bool | None = None,
        use_search: bool | None = None,
        ledger: CostLedger | None = None,
        fixture_dir: Path | str | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.offline = offline
        self.use_browser = self.settings.browser_enabled if use_browser is None else use_browser
        self.use_search = (
            self.settings.enable_search if use_search is None else use_search
        ) and not offline
        self.ledger = ledger or CostLedger()
        self.fixture_dir = fixture_dir
        self._on_event = on_event
        self.cache = PageCache(self.settings.cache_dir, self.settings.cache_enabled and not offline)
        self.http = HttpFetcher(self.settings)
        self.robots = RobotsGate(self.settings)
        self.searcher = SearchEnricher(self.settings)
        self.browser: BrowserFetcher | None = None
        self.client: LLMClient | None = None
        self.fallback_clients: list[LLMClient] = []
        self._started = False

    def _emit(self, event: str, **payload: Any) -> None:
        if self._on_event is None:
            return
        with contextlib.suppress(Exception):  # UI observers must never crash a run
            self._on_event({"event": event, **payload})

    async def __aenter__(self) -> Enricher:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        await self.http.start()
        if not self.offline and self.use_browser:
            self.browser = BrowserFetcher(self.settings)
            await self.browser.start()
        if self.offline:
            logger.info("offline mode: replaying bundled fixtures, no network and no LLM")
            return
        providers = self.settings.resolve_providers()
        built: list[LLMClient] = [
            LLMClient(
                provider,
                model,
                api_key,
                base_url,
                temperature=self.settings.llm_temperature,
                max_tokens=self.settings.llm_max_tokens,
                timeout=self.settings.llm_timeout_s,
                max_retries=self.settings.llm_max_retries,
                ledger=self.ledger,
            )
            for provider, model, api_key, base_url in providers
        ]
        if built:
            self.client = built[0]
            self.fallback_clients = built[1:]
            chain = " -> ".join(f"{c.provider}({c.model})" for c in built)
            logger.info("LLM provider chain: %s", chain)
        else:
            logger.info("no LLM key configured: using the deterministic heuristic extractor")

    async def close(self) -> None:
        if self.browser is not None:
            await self.browser.close()
            self.browser = None
        for client in [self.client, *self.fallback_clients]:
            if client is not None:
                await client.close()
        self.client = None
        self.fallback_clients = []
        await self.http.close()
        self._started = False

    @property
    def provider(self) -> str:
        return self.client.provider if self.client is not None else "none"

    @property
    def model(self) -> str:
        return self.client.model if self.client is not None else "heuristic"

    # ------------------------------------------------------------------ fetch
    async def _fetch(self, url: str, *, allow_browser: bool = True) -> FetchResult:
        """robots gate -> cache -> browser -> HTTP. Never raises."""
        if not await self.robots.allowed(url):
            logger.debug("robots.txt disallows %s", url)
            return FetchResult(
                url=url, via="robots", error="disallowed by robots.txt", blocked="robots.txt"
            )

        cached = self.cache.get_entry(url)
        if cached is not None:
            html, final_url = cached
            return FetchResult(url=url, final_url=final_url, status=200, html=html, via="cache")

        browser_result: FetchResult | None = None
        if allow_browser and self.browser is not None and self.browser.available:
            browser_result = await self.browser.fetch(url)
            if browser_result.ok and len(browser_result.html) >= MIN_HTML_CHARS:
                self.cache.put(url, browser_result.html, final_url=browser_result.final_url or url)
                return browser_result

        http_result = await self.http.fetch(url)
        if http_result.ok and len(http_result.html) >= MIN_HTML_CHARS:
            self.cache.put(url, http_result.html, final_url=http_result.final_url or url)
            return http_result
        if browser_result is not None and browser_result.html and not browser_result.blocked:
            return browser_result
        return http_result

    def _ingest(
        self,
        result: FetchResult,
        role: PageRole,
        sources: list[SourcePage],
        html_blobs: list[str],
    ) -> PageContent | None:
        """Clean a fetch result and record it in the audit trail."""
        if not result.ok:
            sources.append(
                SourcePage(
                    url=result.url,
                    role=role,
                    via=result.via or "http",
                    status=result.status,
                    ok=False,
                    error=(result.error or result.blocked or "fetch failed")[:200],
                    elapsed_ms=result.elapsed_ms,
                )
            )
            return None
        page = clean_html(
            result.html, result.final_url or result.url, role=role, via=result.via or "http"
        )
        if not page.markdown and not page.jsonld:
            sources.append(
                SourcePage(
                    url=page.url,
                    title=page.title,
                    role=role,
                    via=result.via or "http",
                    status=result.status,
                    chars_raw=len(result.html),
                    ok=False,
                    error="empty content after clean-up",
                    elapsed_ms=result.elapsed_ms,
                )
            )
            return None
        sources.append(
            SourcePage(
                url=page.url,
                title=page.title,
                role=page.role,
                via=result.via or "http",
                status=result.status,
                chars_raw=len(result.html),
                chars_clean=len(page.markdown),
                est_tokens=count_tokens(page.markdown),
                elapsed_ms=result.elapsed_ms,
            )
        )
        html_blobs.append(result.html)
        return page

    # ------------------------------------------------------------------ crawl
    def _load_offline(
        self, domain: str, trace: list[TraceStep]
    ) -> tuple[list[PageContent], list[SourcePage]]:
        timer = _Timer(trace, "load_fixture", domain)
        pages = load_fixture(domain, self.fixture_dir)
        if not pages:
            timer.done("no fixture found", ok=False)
            return [], []
        pages = order_pages(pages)
        sources = [
            SourcePage(
                url=page.url,
                title=page.title,
                role=page.role,
                via="fixture",
                status=200,
                chars_clean=len(page.markdown),
                est_tokens=count_tokens(page.markdown),
            )
            for page in pages
        ]
        timer.done(f"{len(pages)} fixture pages")
        logger.info("  loaded %d fixture pages for %s", len(pages), domain)
        return pages, sources

    async def _crawl_online(
        self, domain: str, trace: list[TraceStep], warnings: list[str]
    ) -> tuple[list[PageContent], list[SourcePage], list[str]]:
        home_url = f"https://{domain}"
        pages: list[PageContent] = []
        sources: list[SourcePage] = []
        html_blobs: list[str] = []

        timer = _Timer(trace, "fetch_homepage", home_url)
        result = await self._fetch(home_url)
        home = self._ingest(result, "homepage", sources, html_blobs)
        if home is None:
            reason = result.error or result.blocked or "empty content"
            timer.done(f"failed: {reason}", ok=False)
            warnings.append(f"homepage could not be read: {reason}")
            logger.warning("  homepage failed: %s", reason)
            return pages, sources, html_blobs
        pages.append(home)
        timer.done(f"{len(home.markdown)} chars via {result.via}")
        logger.info("  homepage ok (%s, %d chars clean)", result.via, len(home.markdown))

        timer = _Timer(trace, "discover")
        exclude = {normalize_url(home.url), normalize_url(home_url)}
        candidates = rank_candidates(
            extract_links(result.html, result.final_url or home_url), home_url, exclude=exclude
        )
        sitemap_found = 0
        if len(candidates) < self.settings.max_pages:
            urls = await sitemap_urls(f"https://{domain}")
            sitemap_candidates = candidates_from_sitemap(urls, home_url, exclude)
            sitemap_found = len(sitemap_candidates)
            candidates = _merge_candidates(candidates + sitemap_candidates)
        limit = max(0, self.settings.max_pages - 1)
        picks = _pick_candidates(candidates, limit)
        timer.done(
            f"{len(candidates)} candidates ({sitemap_found} from sitemap), {len(picks)} selected"
        )
        logger.info("  discovered %d candidates, fetching %d", len(candidates), len(picks))

        if picks:
            timer = _Timer(trace, "fetch_candidates", ", ".join(c.path for c in picks))
            results = await asyncio.gather(*(self._fetch(c.url) for c in picks))
            seen_urls = {normalize_url(home.url)}
            seen_hashes = {_content_hash(home.markdown)}
            for candidate, fetched in zip(picks, results, strict=True):
                page = self._ingest(fetched, candidate.role, sources, html_blobs)
                if page is None:
                    warnings.append(
                        f"{candidate.url}: {fetched.error or fetched.blocked or 'unusable'}"
                    )
                    continue
                canon = normalize_url(page.url)
                digest = _content_hash(page.markdown)
                if canon in seen_urls or digest in seen_hashes:
                    warnings.append(f"skipped duplicate content: {candidate.url}")
                    logger.debug("  skipped duplicate page %s -> %s", candidate.url, page.url)
                    continue
                seen_urls.add(canon)
                seen_hashes.add(digest)
                pages.append(page)
            timer.done(f"{len(pages) - 1} unique pages kept")

        pages.extend(
            await self._gap_fill(domain, home_url, pages, trace, sources, html_blobs, warnings)
        )
        logger.info("  crawl complete: %d pages (%s)", len(pages), ", ".join(p.role for p in pages))
        return pages, sources, html_blobs

    async def _gap_fill(
        self,
        domain: str,
        home_url: str,
        pages: list[PageContent],
        trace: list[TraceStep],
        sources: list[SourcePage],
        html_blobs: list[str],
        warnings: list[str],
    ) -> list[PageContent]:
        """Probe well-known paths for roles the site did not link to."""
        missing = [role for role in GAP_ROLES if role not in {p.role for p in pages}]
        if not missing or len(pages) >= self.settings.max_pages:
            return []

        timer = _Timer(trace, "gap_fill", ", ".join(missing))
        visited = {normalize_url(p.url) for p in pages}
        seen_hashes = {_content_hash(p.markdown) for p in pages}
        added: list[PageContent] = []
        probes = 0
        for candidate in probe_candidates(home_url, visited):
            if not missing or len(pages) + len(added) >= self.settings.max_pages:
                break
            if candidate.role not in missing:
                continue
            probes += 1
            result = await self._fetch(candidate.url, allow_browser=False)
            page = self._ingest(result, candidate.role, sources, html_blobs)
            if page is None:
                logger.debug("  probe %s -> %s", candidate.path, result.error or result.blocked)
                continue
            digest = _content_hash(page.markdown)
            if normalize_url(page.url) in visited or digest in seen_hashes:
                logger.debug("  probe %s duplicated an already-read page", candidate.path)
                continue
            visited.add(normalize_url(page.url))
            seen_hashes.add(digest)
            added.append(page)
            missing.remove(candidate.role)
            logger.info(
                "  probe %s filled role=%s (%d chars)",
                candidate.path,
                candidate.role,
                len(page.markdown),
            )
        detail = f"{probes} probes, roles still missing: {', '.join(missing) or 'none'}"
        timer.done(detail)
        if missing:
            warnings.append(f"no page found for: {', '.join(missing)}")
        return added

    # ----------------------------------------------------------------- enrich
    def _effective_budget(
        self, budget_chars: int | None = None, client: LLMClient | None = None
    ) -> int:
        """Context budget for one attempt, clamped to the provider's free tier.

        Groq rejects anything over its tokens-per-minute limit with HTTP 413, so
        the first prompt is sized to fit instead of learning the limit the hard
        way. OpenRouter keeps the full ``budget_chars``.
        """
        active = client if client is not None else self.client
        budget = self.settings.budget_chars if budget_chars is None else budget_chars
        if active is not None and active.provider == "groq":
            budget = min(budget, self.settings.groq_budget_chars)
        return max(MIN_RETRY_BUDGET // 4, budget)

    async def _extract(
        self,
        domain: str,
        pages: list[PageContent],
        signals: SiteSignals,
        budget_chars: int | None = None,
        client: LLMClient | None = None,
    ) -> ExtractionResult:
        active = client if client is not None else self.client
        budget = self._effective_budget(budget_chars, client=active)
        if active is None:
            return HeuristicExtractor().extract(
                domain,
                pages,
                signals,
                budget_chars=budget,
                page_char_limit=self.settings.page_char_limit,
            )
        return await LLMExtractor(active).extract(
            domain,
            pages,
            signals,
            budget_chars=budget,
            page_char_limit=self.settings.page_char_limit,
        )

    async def enrich(self, domain: str) -> CompanyProfile:
        """Crawl, extract, verify and score a single domain. Never raises."""
        started = time.perf_counter()
        host = normalize_domain(domain)
        trace: list[TraceStep] = []
        warnings: list[str] = []
        profile = CompanyProfile(domain=host or domain, website=f"https://{host}" if host else "")

        if not host:
            profile.warnings.append("invalid domain: pass a value like example.com")
            profile.metrics = Metrics(extraction_mode="none")
            profile.trace = trace
            return profile

        logger.info("Enriching %s", host)
        self._emit("domain_start", domain=host)

        if self.offline:
            pages, sources = self._load_offline(host, trace)
            html_blobs: list[str] = []
        else:
            pages, sources, html_blobs = await self._crawl_online(host, trace, warnings)
        for step in trace:
            self._emit(
                "step",
                domain=host,
                step=step.step,
                detail=step.detail,
                duration_ms=step.duration_ms,
                ok=step.ok,
            )

        profile.sources = sources
        profile.trace = trace
        profile.warnings = warnings
        if not pages:
            if not warnings:
                warnings.append("no pages could be fetched")
            profile.ok = False
            profile.metrics = Metrics(
                pages_attempted=len(sources),
                duration_s=round(time.perf_counter() - started, 2),
                extraction_mode="none",
            )
            self._emit("domain_done", domain=host, ok=False, confidence=0.0, warnings=warnings)
            return profile

        timer = _Timer(trace, "signals")
        signals = collect_signals(pages, extra_html="\n".join(html_blobs))
        sig_step = timer.done(
            f"{len(signals.emails)} emails, {len(signals.linkedin_company)} company LinkedIn URLs, "
            f"{len(signals.phones)} phones"
        )
        self._emit("step", domain=host, **sig_step.model_dump())

        cursor = len(self.ledger.calls)
        timer = _Timer(trace, "extract", self.model)
        result: ExtractionResult | None = None
        used_client: LLMClient | None = self.client
        candidates_clients: list[LLMClient] = (
            [self.client, *self.fallback_clients] if self.client is not None else []
        )
        last_reason = ""
        original_client = self.client
        try:
            for idx, llm_client in enumerate(candidates_clients):
                self.client = llm_client
                try:
                    result = await self._extract(host, pages, signals)
                    used_client = llm_client
                    if idx > 0:
                        warnings.append(
                            f"primary LLM failed; succeeded via fallback vendor {llm_client.provider}/{llm_client.model}"
                        )
                    break
                except LLMError as exc:
                    last_reason = str(exc)[:200]
                    effective_budget = self._effective_budget(client=llm_client)
                    retry_budget = max(MIN_RETRY_BUDGET, effective_budget // 3)
                    if _too_large(exc) and retry_budget < effective_budget:
                        logger.warning(
                            "  %s request too large, retrying with %d chars of context",
                            llm_client.provider,
                            retry_budget,
                        )
                        warnings.append(
                            f"{llm_client.provider} request too large ({last_reason[:80]}); retried with {retry_budget} chars"
                        )
                        try:
                            result = await self._extract(
                                host, pages, signals, budget_chars=retry_budget
                            )
                            used_client = llm_client
                            break
                        except LLMError as retry_exc:
                            last_reason = str(retry_exc)[:200]
                    if idx + 1 < len(candidates_clients):
                        nxt = candidates_clients[idx + 1]
                        logger.warning(
                            "  %s failed (%s); falling back to %s/%s",
                            llm_client.provider,
                            last_reason[:80],
                            nxt.provider,
                            nxt.model,
                        )
        finally:
            self.client = original_client
        if result is None:
            if candidates_clients:
                warnings.append(
                    f"LLM extraction failed ({last_reason}); fell back to the heuristic extractor"
                )
                logger.warning("  LLM extraction failed, using heuristic fallback: %s", last_reason)
            used_client = None
            result = HeuristicExtractor().extract(
                host,
                pages,
                signals,
                budget_chars=self.settings.budget_chars,
                page_char_limit=self.settings.page_char_limit,
            )
        if result.errors:
            warnings.extend(f"LLM output repaired: {err[:160]}" for err in result.errors)
        filled: list[str] = []
        fallback_draft: LLMDraft | None = None
        if result.mode.startswith("llm:"):
            # The model often leaves the softer fields empty; the deterministic
            # extractor can fill those blanks from the very same pages.
            fallback_draft = HeuristicExtractor().build_draft(host, pages, signals)
            filled = fill_blanks(result.draft, fallback_draft)
            if filled:
                warnings.append(
                    "backfilled from deterministic signals: fields: " + ", ".join(filled)
                )
        ext_step = timer.done(
            f"{result.mode}, {result.chars_sent} chars sent, {result.llm_calls} LLM call(s)"
            + (f", +{len(filled)} field(s) backfilled" if filled else "")
        )
        self._emit("step", domain=host, **ext_step.model_dump())

        timer = _Timer(trace, "verify")
        draft = result.draft
        haystack = build_haystack(pages)
        evidence = verify_evidence(draft.evidence, haystack, pages)
        contacts = clean_contacts(draft, signals, haystack, warnings)
        leaders = build_leaders(
            draft.leadership, pages, signals, haystack, company_name=draft.company_name
        )
        if fallback_draft is not None and len(leaders) < TARGET_LEADERS:
            extras = _extra_leaders(
                leaders, fallback_draft, pages, signals, haystack, draft.company_name
            )
            if extras:
                leaders.extend(extras)
                warnings.append(
                    "leadership topped up from deterministic signals: "
                    + ", ".join(leader.name for leader in extras)
                )

        # Optional external enrichment (Wikidata zero-key + Tavily/Serper LinkedIn lookup).
        enrichment_sources: list[str] = []
        founding_year = ""
        if self.use_search:
            s_timer = _Timer(trace, "search_enrich")
            delta = await self.searcher.enrich(
                domain=host,
                company_name=draft.company_name.strip() or host.split(".")[0].capitalize(),
                existing_leaders=leaders,
                need_hq=not draft.hq_location.strip(),
                need_employees=not draft.employee_range.strip(),
                need_founding_year=True,
            )
            if delta.hq_location and not draft.hq_location.strip():
                draft.hq_location = delta.hq_location
            if delta.employee_range and not draft.employee_range.strip():
                draft.employee_range = delta.employee_range
            if delta.founding_year:
                founding_year = delta.founding_year
            if delta.new_leaders:
                leaders.extend(delta.new_leaders)
            if delta.linkedin_updates:
                for leader in leaders:
                    hit = delta.linkedin_updates.get(leader.name.strip().lower())
                    if hit and not leader.linkedin_url:
                        leader.linkedin_url, leader.linkedin_source = hit
                        leader.confidence = round(min(leader.confidence + 0.08, 0.98), 2)
            enrichment_sources.extend(delta.sources_used)
            warnings.extend(delta.notes)
            s_step = s_timer.done(
                ", ".join(delta.sources_used) if delta.sources_used else "no external gaps filled"
            )
            self._emit("step", domain=host, **s_step.model_dump())

        confidence, breakdown = score_confidence(
            draft, contacts, leaders, evidence, draft.self_confidence
        )
        verified = sum(1 for item in evidence if item.verified)
        if evidence and verified < len(evidence):
            warnings.append(
                f"{len(evidence) - verified} of {len(evidence)} evidence quotes were not matched verbatim"
            )
        ver_step = timer.done(
            f"{verified}/{len(evidence)} quotes verified, confidence {confidence:.2f}"
        )
        self._emit("step", domain=host, **ver_step.model_dump())

        profile.company_name = draft.company_name.strip() or host.split(".")[0].capitalize()
        profile.overview = draft.overview.strip()
        profile.target_audience = draft.target_audience.strip()
        profile.industry = draft.industry.strip()
        profile.hq_location = draft.hq_location.strip()
        profile.business_model = draft.business_model.strip()
        profile.employee_range = draft.employee_range.strip()
        profile.founding_year = founding_year
        profile.enrichment_sources = enrichment_sources
        profile.products = [item.strip() for item in draft.products if item and item.strip()][:8]
        profile.contacts = contacts
        profile.leadership = leaders
        profile.evidence = evidence
        profile.confidence = confidence
        profile.confidence_breakdown = breakdown
        profile.ok = bool(profile.overview or contacts.emails or leaders)

        calls, tokens_in, tokens_out, cost = self.ledger.snapshot(cursor)
        chars_scraped = sum(len(blob) for blob in html_blobs) or sum(len(p.markdown) for p in pages)
        active_provider = used_client.provider if used_client is not None else "none"
        active_model = used_client.model if used_client is not None else "heuristic"
        profile.metrics = Metrics(
            pages_attempted=len(sources),
            pages_ok=len(pages),
            chars_scraped=chars_scraped,
            chars_sent=result.chars_sent,
            token_savings_pct=_savings(chars_scraped, result.chars_sent),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            llm_calls=calls,
            cost_usd=cost,
            duration_s=round(time.perf_counter() - started, 2),
            extraction_mode=result.mode,
            provider=active_provider,
            model=active_model,
        )
        self._emit(
            "domain_done",
            domain=host,
            ok=profile.ok,
            company_name=profile.company_name,
            confidence=confidence,
            leaders=len(leaders),
            emails=len(contacts.emails),
            cost_usd=cost,
            duration_s=profile.metrics.duration_s,
            profile=profile.model_dump(mode="json"),
        )
        logger.info(
            "  %s -> %s | confidence %.2f | %d page(s) | %.2fs | %s",
            host,
            profile.company_name,
            confidence,
            len(pages),
            profile.metrics.duration_s,
            result.mode,
        )
        return profile

    async def enrich_all(self, domains: list[str]) -> RunReport:
        """Enrich every domain in order; one bad domain never kills the batch."""
        started = time.perf_counter()
        profiles: list[CompanyProfile] = []
        for raw in domains:
            try:
                profiles.append(await self.enrich(raw))
            except Exception as exc:  # noqa: BLE001 - keep the batch alive
                logger.exception("unexpected failure while enriching %s", raw)
                profiles.append(
                    CompanyProfile(
                        domain=normalize_domain(raw) or raw,
                        ok=False,
                        warnings=[f"unexpected error: {type(exc).__name__}: {exc}"[:300]],
                    )
                )
        return RunReport(
            provider=self.provider,
            model=self.model,
            targets=[normalize_domain(d) or d for d in domains],
            totals=_sum_metrics(profiles, round(time.perf_counter() - started, 2)),
            profiles=profiles,
        )


# --------------------------------------------------------------------- helpers
#: HTML shorter than this after a "successful" fetch is treated as a JS shell.
MIN_HTML_CHARS = 400

#: We aim for this many verified leaders before asking the heuristic for help.
TARGET_LEADERS = 3


def _extra_leaders(
    existing: list[Leader],
    fallback: LLMDraft,
    pages: list[PageContent],
    signals: SiteSignals,
    haystack: str,
    company_name: str | None = None,
) -> list[Leader]:
    """Deterministic leaders the model missed, held to the same grounding rules.

    The heuristic is only a *candidate* generator here: :func:`build_leaders`
    still drops investors, testimonial credits and anyone whose role cannot be
    found next to their name.
    """
    known = {leader.name.strip().lower() for leader in existing}
    drafts = [item for item in fallback.leadership if item.name.strip().lower() not in known]
    if not drafts:
        return []
    verified = build_leaders(drafts, pages, signals, haystack, company_name=company_name)
    return verified[: max(0, TARGET_LEADERS - len(existing))]


class _Timer:
    """Tiny helper that appends a :class:`TraceStep` when the block exits."""

    def __init__(self, trace: list[TraceStep], step: str, detail: str = "") -> None:
        self._trace = trace
        self._entry = TraceStep(step=step, detail=detail)
        self._started = time.perf_counter()

    def done(self, detail: str | None = None, ok: bool = True) -> TraceStep:
        self._entry.duration_ms = int((time.perf_counter() - self._started) * 1000)
        self._entry.ok = ok
        if detail is not None:
            self._entry.detail = detail[:400]
        self._trace.append(self._entry)
        return self._entry


def _content_hash(markdown: str) -> str:
    """Fingerprint normalized text to skip redirect duplicates (e.g. /team -> /pricing)."""
    normalized = " ".join((markdown or "").lower().split())
    return hashlib.sha1(normalized[:4000].encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def _savings(scraped: int, sent: int) -> float:
    """Percentage of scraped characters that never reached the LLM."""
    if scraped <= 0:
        return 0.0
    return round(max(0.0, min(100.0, (1 - sent / scraped) * 100)), 1)


def _merge_candidates(candidates: list[Candidate]) -> list[Candidate]:
    """De-duplicate by URL, keeping the highest score, best first."""
    best: dict[str, Candidate] = {}
    for candidate in candidates:
        existing = best.get(candidate.url)
        if existing is None or candidate.score > existing.score:
            best[candidate.url] = candidate
    return sorted(best.values(), key=lambda c: (-c.score, c.url))


def _pick_candidates(candidates: list[Candidate], limit: int) -> list[Candidate]:
    """Keep the best candidates but cap each role so one section cannot fill the budget."""
    picked: list[Candidate] = []
    per_role: dict[str, int] = {}
    for candidate in candidates:
        if len(picked) >= limit:
            break
        used = per_role.get(candidate.role, 0)
        cap = 1 if candidate.role == "other" else 2
        if used >= cap:
            continue
        picked.append(candidate)
        per_role[candidate.role] = used + 1
    return picked


def _sum_metrics(profiles: list[CompanyProfile], duration_s: float) -> Metrics:
    """Aggregate per-profile metrics into the run totals."""
    totals = Metrics(duration_s=duration_s)
    for profile in profiles:
        metrics = profile.metrics
        totals.pages_attempted += metrics.pages_attempted
        totals.pages_ok += metrics.pages_ok
        totals.chars_scraped += metrics.chars_scraped
        totals.chars_sent += metrics.chars_sent
        totals.tokens_in += metrics.tokens_in
        totals.tokens_out += metrics.tokens_out
        totals.llm_calls += metrics.llm_calls
        totals.cost_usd = round(totals.cost_usd + metrics.cost_usd, 6)
    totals.token_savings_pct = _savings(totals.chars_scraped, totals.chars_sent)

    modes = {
        p.metrics.extraction_mode for p in profiles if p.metrics.extraction_mode not in ("", "none")
    }
    totals.extraction_mode = (
        next(iter(modes)) if len(modes) == 1 else ("mixed" if modes else "none")
    )
    providers = {p.metrics.provider for p in profiles if p.metrics.provider not in ("", "none")}
    totals.provider = (
        next(iter(providers)) if len(providers) == 1 else ("mixed" if providers else "none")
    )
    models = {p.metrics.model for p in profiles if p.metrics.model}
    totals.model = next(iter(models)) if len(models) == 1 else ("mixed" if models else "")
    return totals
