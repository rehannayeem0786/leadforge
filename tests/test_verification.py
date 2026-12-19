"""Grounding checks: quotes, contacts, leaders and the confidence score."""

from __future__ import annotations

from leadforge.extraction.signals import collect_signals
from leadforge.models import ContactPoints, Evidence, LeaderDraft, LLMDraft, PageContent
from leadforge.verification import (
    build_haystack,
    build_leaders,
    clean_contacts,
    is_foreign_founder,
    quote_in_text,
    role_near_name,
    score_confidence,
    verify_evidence,
)

TEAM_PAGE = PageContent(
    url="https://acme.com/team",
    role="team",
    markdown=(
        "Acme builds API tools for developers.\n\n"
        "Jane Doe, Chief Executive Officer\n\n"
        "Reach us at sales@acme.com or +1 (415) 555-0142.\n\n"
        "https://www.linkedin.com/company/acme"
    ),
)


def test_quote_in_text_ignores_case_and_whitespace() -> None:
    haystack = build_haystack([TEAM_PAGE])
    assert quote_in_text("acme builds api tools for developers", haystack)
    assert not quote_in_text("Acme builds mobile games for kids", haystack)


def test_quote_in_text_rejects_quotes_too_short_to_verify() -> None:
    haystack = build_haystack([TEAM_PAGE])
    assert not quote_in_text("Acme", haystack)
    assert not quote_in_text("", haystack)


def test_verify_evidence_repairs_and_reattributes_urls() -> None:
    haystack = build_haystack([TEAM_PAGE])
    checked = verify_evidence(
        [
            Evidence(
                url="httpshttps://acme.com/team",
                quote="Acme builds API tools for developers",
            ),
            Evidence(url="https://not-a-page.example/x", quote="Jane Doe, Chief Executive Officer"),
            Evidence(url="https://acme.com/unknown", quote="Acme was founded on Mars"),
        ],
        haystack,
        [TEAM_PAGE],
    )
    assert checked[0].url == "https://acme.com/team"
    assert checked[0].verified is True
    assert checked[1].url == "https://acme.com/team"  # re-attributed to the page with the quote
    assert checked[2].verified is False
    assert checked[2].url == "https://acme.com/unknown"  # unverified claims are left as claimed


def test_verify_evidence_flags_each_item_independently() -> None:
    haystack = build_haystack([TEAM_PAGE])
    checked = verify_evidence(
        [
            Evidence(url="https://acme.com/team", quote="Acme builds API tools for developers"),
            Evidence(url="https://acme.com/team", quote="Acme was founded on Mars in 1999"),
        ],
        haystack,
    )
    assert [item.verified for item in checked] == [True, False]


def test_clean_contacts_drops_fabricated_values() -> None:
    signals = collect_signals([TEAM_PAGE])
    haystack = build_haystack([TEAM_PAGE])
    warnings: list[str] = []
    draft = LLMDraft(
        emails=["sales@acme.com", "nobody@acme.com"],
        phone_numbers=["+1 (415) 555-0142", "+1 (999) 555-0000"],
        linkedin_company_url="https://www.linkedin.com/company/acme",
    )
    contacts = clean_contacts(draft, signals, haystack, warnings)
    assert contacts.emails == ["sales@acme.com"]
    assert contacts.role_emails == ["sales@acme.com"]
    assert contacts.phone_numbers == ["+1 (415) 555-0142"]
    assert contacts.linkedin_company_url == "https://www.linkedin.com/company/acme"
    assert len(warnings) == 2
    assert any("nobody@acme.com" in warning for warning in warnings)


def test_clean_contacts_keeps_contact_page_from_signals() -> None:
    page = TEAM_PAGE.model_copy(update={"role": "contact", "url": "https://acme.com/contact"})
    signals = collect_signals([page])
    contacts = clean_contacts(LLMDraft(), signals, build_haystack([page]), [])
    assert contacts.contact_page == "https://acme.com/contact"
    assert contacts.emails == []


def test_build_leaders_attaches_provenance_and_confidence() -> None:
    signals = collect_signals([TEAM_PAGE])
    haystack = build_haystack([TEAM_PAGE])
    leaders = build_leaders(
        [
            LeaderDraft(
                name="Jane Doe",
                role="Chief Executive Officer",
                evidence_quote="Jane Doe, Chief Executive Officer",
            )
        ],
        [TEAM_PAGE],
        signals,
        haystack,
    )
    assert len(leaders) == 1
    leader = leaders[0]
    assert leader.source_url == "https://acme.com/team"
    assert leader.evidence.verified is True
    assert 0.8 <= leader.confidence <= 0.98


def test_build_leaders_deduplicates_names_case_insensitively() -> None:
    signals = collect_signals([TEAM_PAGE])
    leaders = build_leaders(
        [LeaderDraft(name="Jane Doe", role="CEO"), LeaderDraft(name="jane doe", role="CEO")],
        [TEAM_PAGE],
        signals,
        build_haystack([TEAM_PAGE]),
    )
    assert len(leaders) == 1


def test_investors_are_not_counted_as_leadership() -> None:
    page = PageContent(
        url="https://supabase.com/company",
        role="about",
        markdown="Backers\n\nGuillermo Rauch - Vercel Founder\n\nPaul Copplestone - Supabase Cofounder",
    )
    haystack = build_haystack([page])
    signals = collect_signals([page])
    leaders = build_leaders(
        [
            LeaderDraft(
                name="Guillermo Rauch",
                role="Vercel Founder",
                evidence_quote="Guillermo Rauch - Vercel Founder",
            ),
            LeaderDraft(
                name="Paul Copplestone",
                role="Supabase Cofounder",
                evidence_quote="Paul Copplestone - Supabase Cofounder",
            ),
        ],
        [page],
        signals,
        haystack,
        company_name="Supabase",
    )
    assert [leader.name for leader in leaders] == ["Paul Copplestone"]
    assert is_foreign_founder("Vercel Founder", "Supabase") is True
    assert is_foreign_founder("Co-founder and CEO", "Supabase") is False
    assert is_foreign_founder("Vercel Founder", None) is False


def test_a_customer_testimonial_does_not_promote_the_customer() -> None:
    page = PageContent(
        url="https://vapi.ai",
        role="homepage",
        markdown=(
            "“We went from zero to production in two weeks, and 100% of our inbound "
            "calls are handled.” — Jason Mitura\n\n"
            "Book a demo. Pricing starts at $0.99 per hour of talk time."
        ),
    )
    haystack = build_haystack([page])
    leaders = build_leaders(
        [
            LeaderDraft(
                name="Jason Mitura",
                role="VP of Software Development",
                evidence_quote="We went from zero to production in two weeks",
            )
        ],
        [page],
        collect_signals([page]),
        haystack,
        company_name="Vapi",
    )
    assert leaders == []
    assert role_near_name(haystack, "jason mitura", ["software", "development"]) is False


def test_quote_attribution_and_case_study_card_are_not_leadership() -> None:
    """Both real cases: Supabase's sales page quote and Vapi's customer card."""
    sales = PageContent(
        url="https://supabase.com/contact/sales",
        role="contact",
        markdown=(
            "[Contact support](https://supabase.com/support)\n\n"
            '"My biggest regret is not having gone with Supabase from the beginning."\n\n'
            "Jakob Steinn Co-founder & Tech Lead"
        ),
    )
    story = PageContent(
        url="https://vapi.ai/solutions/contact-center",
        role="other",
        markdown=(
            "Jason Mitura\n\nVP, Software Development"
            "[Read the case study](https://vapi.ai/customers/amazon-ring)"
        ),
    )
    cases = [
        (
            sales,
            LeaderDraft(
                name="Jakob Steinn",
                role="Co-founder & Tech Lead",
                evidence_quote="Jakob Steinn Co-founder & Tech Lead",
            ),
        ),
        (
            story,
            LeaderDraft(
                name="Jason Mitura",
                role="VP, Software Development",
                evidence_quote="Jason Mitura - VP, Software Development",
            ),
        ),
    ]
    for page, draft in cases:
        leaders = build_leaders(
            [draft], [page], collect_signals([page]), build_haystack([page]), company_name="X"
        )
        assert leaders == [], draft.name


def test_a_bio_under_a_heading_is_kept_even_next_to_a_quote() -> None:
    page = PageContent(
        url="https://acme.com/team",
        role="team",
        markdown=(
            "\u201cAcme doubled our revenue in a quarter.\u201d \u2014 Jane Roe, CTO\n\n"
            "### Jane Doe\n\nChief Executive Officer"
        ),
    )
    leaders = build_leaders(
        [LeaderDraft(name="Jane Doe", role="Chief Executive Officer", evidence_quote="Jane Doe")],
        [page],
        collect_signals([page]),
        build_haystack([page]),
    )
    assert [leader.name for leader in leaders] == ["Jane Doe"]


def test_score_confidence_is_bounded_and_explained() -> None:
    draft = LLMDraft(overview="Acme builds APIs.", emails=["sales@acme.com"])
    contacts = ContactPoints(emails=["sales@acme.com"])
    score, breakdown = score_confidence(
        draft, contacts, [], [Evidence(quote="acme builds apis", verified=True)], 0.8
    )
    assert 0 < score <= 1
    assert "overview" in breakdown and "contacts" in breakdown
    assert "evidence_verified" in breakdown
