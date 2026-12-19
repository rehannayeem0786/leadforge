"""The zero-key heuristic extractor, exercised on the bundled fixtures."""

from __future__ import annotations

from leadforge.extraction.signals import collect_signals
from leadforge.llm.heuristic import HeuristicExtractor, fill_blanks
from leadforge.models import LLMDraft, PageContent


def test_heuristic_extracts_the_postman_profile(postman_pages: list[PageContent]) -> None:
    signals = collect_signals(postman_pages)
    result = HeuristicExtractor().extract("postman.com", postman_pages, signals)

    assert result.mode == "heuristic"
    assert result.llm_calls == 0
    draft = result.draft
    assert draft.company_name == "Postman"
    assert draft.overview.startswith("Postman is the world's leading API platform")
    assert "San Francisco" in draft.hq_location
    assert "api" in draft.industry.lower()
    assert "support@postman.com" in draft.emails
    assert "API Client" in draft.products


def test_fill_blanks_only_touches_empty_fields() -> None:
    draft = LLMDraft(industry="Voice AI", overview="Vapi builds voice agents.")
    fallback = LLMDraft(
        industry="Something else",
        overview="Ignored",
        hq_location="San Francisco, CA, US",
        business_model="Usage-based SaaS",
        target_audience="",
    )
    filled = fill_blanks(draft, fallback)
    assert filled == ["hq_location", "business_model"]
    assert draft.industry == "Voice AI"  # an LLM answer is never overwritten
    assert draft.overview == "Vapi builds voice agents."
    assert draft.hq_location == "San Francisco, CA, US"
    assert fill_blanks(draft, fallback) == []  # idempotent


def test_heuristic_reads_roles_without_bleeding_into_the_next_name(
    postman_pages: list[PageContent],
) -> None:
    draft = HeuristicExtractor().build_draft(
        "postman.com", postman_pages, collect_signals(postman_pages)
    )
    roles = {leader.name: leader.role for leader in draft.leadership}
    assert roles["Abhinav Asthana"] == "Co-founder and Chief Executive Officer"
    assert roles["Ankit Sobti"] == "Co-founder and Chief Technology Officer"
    assert draft.leadership[0].linkedin_url == "https://www.linkedin.com/in/abhinavasthana"


def test_heuristic_industry_detection_is_site_specific(
    postman_pages: list[PageContent], vapi_pages: list[PageContent]
) -> None:
    extractor = HeuristicExtractor()
    postman = extractor.build_draft("postman.com", postman_pages, collect_signals(postman_pages))
    vapi = extractor.build_draft("vapi.ai", vapi_pages, collect_signals(vapi_pages))
    assert postman.industry != vapi.industry
    assert "voice" in vapi.industry.lower()


def test_heuristic_never_invents_emails(postman_pages: list[PageContent]) -> None:
    signals = collect_signals(postman_pages)
    draft = HeuristicExtractor().build_draft("postman.com", postman_pages, signals)
    assert set(draft.emails) <= set(signals.emails)
    assert draft.self_confidence <= 0.7


def test_heuristic_handles_an_empty_page_list() -> None:
    draft = HeuristicExtractor().build_draft("empty.example", [], collect_signals([]))
    assert draft.company_name == "Empty"
    assert draft.emails == []
    assert draft.leadership == []
