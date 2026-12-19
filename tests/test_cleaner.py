"""HTML cleaning: HTML -> PageContent (markdown, metadata, JSON-LD)."""

from __future__ import annotations

from leadforge.extraction.cleaner import clean_html
from leadforge.models import PageContent

SAMPLE_HTML = """<!doctype html>
<html><head>
<title>Acme - Developer Tools</title>
<meta name="description" content="Acme builds tools for API teams.">
<script type="application/ld+json">
{"@context": "https://schema.org", "@type": "Organization", "name": "Acme"}
</script>
</head>
<body>
<nav>Home About Pricing</nav>
<main>
<h1>Acme</h1>
<p>Acme builds developer tools that help engineering teams design, test and ship APIs with
confidence every single day.</p>
<p>Acme is headquartered in Austin, Texas. Talk to us at sales@acme.com.</p>
<script>console.log('tracking-pixel')</script>
</main>
<footer>(c) 2026 Acme. All rights reserved.</footer>
</body></html>"""


def test_clean_html_keeps_text_metadata_and_jsonld() -> None:
    page = clean_html(SAMPLE_HTML, "https://acme.com/", role="homepage")
    assert page.url == "https://acme.com/"
    assert page.role == "homepage"
    assert page.title == "Acme - Developer Tools"
    assert page.description == "Acme builds tools for API teams."
    assert page.jsonld and page.jsonld[0]["name"] == "Acme"
    assert "developer tools" in page.markdown.lower()
    assert "sales@acme.com" in page.markdown


def test_clean_html_strips_scripts_and_boilerplate() -> None:
    page = clean_html(SAMPLE_HTML, "https://acme.com/")
    assert "tracking-pixel" not in page.markdown
    assert "all rights reserved" not in page.markdown.lower()


def test_clean_html_handles_empty_input() -> None:
    page = clean_html("", "https://acme.com/")
    assert isinstance(page, PageContent)
    assert page.markdown == ""
    assert page.title == ""
    assert page.jsonld == []
