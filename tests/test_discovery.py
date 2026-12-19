"""URL scoring, de-duplication and ranking used by the crawler."""

from __future__ import annotations

from leadforge.discovery import (
    normalize_url,
    probe_candidates,
    rank_candidates,
    same_site,
    score_url,
)


def test_team_and_about_are_scored_and_typed() -> None:
    team = score_url("https://acme.com/team")
    about = score_url("https://acme.com/about")
    assert team is not None and about is not None
    assert team[1] == "team"
    assert about[1] == "about"
    assert team[0] > about[0]


def test_blog_assets_and_support_pages_are_rejected() -> None:
    assert score_url("https://acme.com/blog/why-apis-matter") is None
    assert score_url("https://acme.com/whitepaper.pdf") is None
    assert score_url("https://acme.com/support") is None


def test_user_workspace_collections_are_not_company_pages() -> None:
    """Postman's public workspaces matched the ``team`` rule and wasted a fetch."""
    assert (
        score_url(
            "https://www.postman.com/adyendev/adyen-apis/collection/ya9rx75/management-api-v3",
            "team",
        )
        is None
    )
    assert (
        score_url(
            "https://www.postman.com/movertis-dev/team-workspace/collection/1qcwg6d/movertis-api",
            "Team",
        )
        is None
    )


def test_anchor_text_boosts_score() -> None:
    plain = score_url("https://acme.com/company")
    boosted = score_url("https://acme.com/company", anchor="Meet our leadership team")
    assert plain is not None and boosted is not None
    assert boosted[0] > plain[0]


def test_same_site_treats_www_as_the_same_site() -> None:
    assert same_site("https://www.acme.com/about", "https://acme.com/")
    assert not same_site("https://evil.com/acme", "https://acme.com/")


def test_normalize_url_drops_fragment_query_and_trailing_slash() -> None:
    assert normalize_url("https://Acme.com/about/?utm_source=x#top") == "https://acme.com/about"
    assert normalize_url("https://acme.com/") == "https://acme.com/"


def test_rank_candidates_filters_offsite_and_orders_by_score() -> None:
    links = [
        ("https://acme.com/blog/post", "Blog"),
        ("https://other.com/team", "Our team"),
        ("https://acme.com/about", "About us"),
        ("https://acme.com/team/", "Our team"),
        ("https://acme.com/team", "Leadership"),
    ]
    ranked = rank_candidates(links, "https://acme.com/")
    urls = [candidate.url for candidate in ranked]
    assert urls[0] == "https://acme.com/team"
    assert "https://acme.com/about" in urls
    assert not any("other.com" in url or "/blog/" in url for url in urls)
    assert len(urls) == len(set(urls))


def test_rank_candidates_honours_exclusions() -> None:
    ranked = rank_candidates(
        [("https://acme.com/team", "Team")],
        "https://acme.com/",
        exclude={"https://acme.com/team"},
    )
    assert ranked == []


def test_probe_candidates_skip_visited_urls() -> None:
    probes = probe_candidates("https://acme.com/", exclude={"https://acme.com/team"})
    urls = {candidate.url for candidate in probes}
    assert "https://acme.com/team" not in urls
    assert "https://acme.com/about" in urls
    assert all(candidate.source == "probe" for candidate in probes)
