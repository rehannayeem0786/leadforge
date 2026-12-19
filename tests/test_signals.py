"""Deterministic signal extraction (regex / JSON-LD, no LLM)."""

from __future__ import annotations

from leadforge.extraction.signals import (
    collect_signals,
    extract_emails,
    extract_linkedin,
    extract_phones,
    is_role_email,
    jsonld_org_hint,
    linkedin_for_name,
)
from leadforge.models import PageContent


def test_extract_emails_lowercases_dedupes_and_blocks_placeholders() -> None:
    text = "Sales: Sales@Acme.com, support@acme.com, name@example.com, logo@2x.png"
    assert extract_emails(text) == ["sales@acme.com", "support@acme.com"]


def test_role_mailboxes_are_recognised() -> None:
    assert is_role_email("sales@acme.com")
    assert is_role_email("team+eu@acme.com")
    assert not is_role_email("jane.doe@acme.com")


def test_extract_linkedin_splits_company_and_people() -> None:
    text = "https://www.linkedin.com/company/acme-inc/ and https://linkedin.com/in/Jane-Doe"
    companies, people = extract_linkedin(text)
    assert companies == ["https://www.linkedin.com/company/acme-inc"]
    assert people == {"jane-doe": ["https://www.linkedin.com/in/Jane-Doe"]}


def test_extract_phones_keeps_formatted_numbers_only() -> None:
    phones = extract_phones("Call +1 (415) 555-0142 or 415.555.0199; zip 94105")
    assert phones[0] == "+1 (415) 555-0142"
    assert len(phones) == 2


def test_extract_phones_rejects_url_ids_and_implausible_groupings() -> None:
    """Ashby job URLs contain UUID slices that look like 4-4-4 phone numbers."""
    text = (
        "Apply: https://jobs.example.com/acme/98ef6a11-9898-4960-9931-1264285849f3\n"
        "Reference b566fbf8-2894-4314-9533-8fa920e80c19\n"
        "Call +1 844 439 8274 or +81-3-6843-3777; order 1234567890123"
    )
    assert extract_phones(text) == ["+1 844 439 8274", "+81-3-6843-3777"]


def test_jsonld_org_hint_flattens_organisation_fields() -> None:
    orgs = [
        {
            "@type": "Organization",
            "name": "Acme",
            "numberOfEmployees": {"value": 42},
            "address": {"addressLocality": "Austin", "addressRegion": "TX", "addressCountry": "US"},
        }
    ]
    hint = jsonld_org_hint(orgs)
    assert hint["name"] == "Acme"
    assert hint["numberOfEmployees"] == 42
    assert hint["address"] == "Austin, TX, US"


def test_linkedin_for_name_requires_two_matching_name_tokens() -> None:
    page = PageContent(
        url="https://acme.com/team",
        role="team",
        markdown="Jane Doe - https://www.linkedin.com/in/janedoe",
    )
    signals = collect_signals([page])
    assert linkedin_for_name("Jane Doe", signals) == "https://www.linkedin.com/in/janedoe"
    assert linkedin_for_name("Jane Roe", signals) is None


def test_collect_signals_orders_role_emails_first_and_tracks_sources() -> None:
    page = PageContent(
        url="https://acme.com/contact",
        role="contact",
        markdown="Email jane@acme.com or sales@acme.com",
    )
    signals = collect_signals([page])
    assert signals.emails == ["sales@acme.com", "jane@acme.com"]
    assert signals.role_emails == ["sales@acme.com"]
    assert signals.email_sources["jane@acme.com"] == ["https://acme.com/contact"]
    assert signals.contact_pages == ["https://acme.com/contact"]
