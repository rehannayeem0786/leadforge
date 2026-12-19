"""Tests for bug fixes & upgrades (discovery, tel phones, cache redirects, provider chain)."""

from __future__ import annotations

from pathlib import Path

from leadforge.agent import _content_hash
from leadforge.config import Settings
from leadforge.discovery import score_url
from leadforge.extraction.signals import SiteSignals, extract_phones
from leadforge.fetching.cache import PageCache
from leadforge.models import ContactPoints, LLMDraft
from leadforge.verification import clean_contacts, score_confidence


def test_discovery_rejects_product_contact_update_agent() -> None:
    assert score_url("https://vapi.ai/custom-agents/contact-update-agent") is None
    assert score_url("https://vapi.ai/solutions/contact-center") is None
    assert score_url("https://supabase.com/contact-us") == (9.0, "contact")
    assert score_url("https://postman.com/contact") == (9.0, "contact")
    assert score_url("https://postman.com/company/about-postman") is not None


def test_extract_phones_catches_tel_uri_and_e164() -> None:
    text = "Call us at [1-844-HEY-VAPI](tel:+18444398274) today."
    phones = extract_phones(text)
    assert "+18444398274" in phones


def test_extract_phones_rejects_svg_coordinates_and_versions() -> None:
    noise = '<svg><path d="M72.3621 157.091 L81.9642 171.877"/></svg> v1.5179.1032'
    assert extract_phones(noise) == []


def test_cache_preserves_redirect_final_url(tmp_path: Path) -> None:
    cache = PageCache(tmp_path / "cache", enabled=True)
    cache.put(
        "https://postman.com/team",
        "<html><body>Pricing page</body></html>",
        final_url="https://postman.com/pricing",
    )
    entry = cache.get_entry("https://postman.com/team")
    assert entry is not None
    html, final_url = entry
    assert "Pricing page" in html
    assert final_url == "https://postman.com/pricing"


def test_content_hash_ignores_whitespace_and_case() -> None:
    assert _content_hash("Hello   World\nPlans") == _content_hash("hello world plans")
    assert _content_hash("About us") != _content_hash("Pricing table")


def test_clean_contacts_backfills_signal_phones() -> None:
    draft = LLMDraft(phone_numbers=[])
    signals = SiteSignals(phones=["+18444398274"], contact_pages=["https://vapi.ai/contact"])
    warnings: list[str] = []
    contacts = clean_contacts(draft, signals, "call +18444398274", warnings)
    assert contacts.phone_numbers == ["+18444398274"]


def test_score_confidence_rewards_verified_phone_when_no_email() -> None:
    draft = LLMDraft(overview="Voice AI platform.")
    contacts = ContactPoints(phone_numbers=["+18444398274"])
    score, breakdown = score_confidence(draft, contacts, [], [], 0.7)
    assert breakdown.get("contacts", 0) > 0
    assert score > 0.14


def test_resolve_providers_builds_groq_then_openrouter_chain() -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="auto",
        groq_api_key="gsk_test",
        openrouter_api_key="sk-or-test",
    )
    chain = settings.resolve_providers()
    assert [row[0] for row in chain] == ["groq", "openrouter"]
    assert settings.resolve_provider()[0] == "groq"
