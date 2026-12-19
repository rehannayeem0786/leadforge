"""Tests for optional Tavily/Serper/Wikidata enrichment helpers."""

from __future__ import annotations

from leadforge.search import (
    _first_matching_linkedin,
    _name_matches_slug,
    _pick_company_entity,
    _quantity_value,
    _time_year,
)


def test_name_matches_slug_requires_name_tokens() -> None:
    assert _name_matches_slug("Abhinav Asthana", "abhinav-asthana-123")
    assert _name_matches_slug("Paul Copplestone", "paulcopplestone")
    assert not _name_matches_slug("Paul Copplestone", "unrelated-person")
    assert not _name_matches_slug("Abhinav Asthana", "john-asthana")


def test_first_matching_linkedin_picks_valid_personal_profile() -> None:
    urls = [
        "https://www.linkedin.com/company/postman-platform",
        "https://www.linkedin.com/in/someone-else",
        "https://in.linkedin.com/in/abhinavasthana/",
    ]
    assert _first_matching_linkedin("Abhinav Asthana", urls) == (
        "https://www.linkedin.com/in/abhinavasthana"
    )
    assert _first_matching_linkedin("Jane Doe", urls) is None


def test_pick_company_entity_verifies_official_website() -> None:
    candidates = [{"id": "Q1"}, {"id": "Q2"}]
    entities = {
        "Q1": {"claims": {"P856": [{"mainsnak": {"datavalue": {"value": "https://other.org"}}}]}},
        "Q2": {
            "claims": {"P856": [{"mainsnak": {"datavalue": {"value": "https://www.vapi.ai/"}}}]}
        },
    }
    picked = _pick_company_entity("vapi.ai", candidates, entities)
    assert picked is not None
    assert picked[0] == "Q2"
    assert _pick_company_entity("unknown.dev", candidates, entities) is None


def test_wikidata_time_and_quantity_helpers() -> None:
    claims = {
        "P571": [{"mainsnak": {"datavalue": {"value": {"time": "+2014-00-00T00:00:00Z"}}}}],
        "P1128": [{"mainsnak": {"datavalue": {"value": {"amount": "+1200"}}}}],
    }
    assert _time_year(claims, "P571") == "2014"
    assert _quantity_value(claims, "P1128") == "1,200"
