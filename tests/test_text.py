"""Text helpers: normalisation, boilerplate filtering and quote extraction."""

from __future__ import annotations

from leadforge.extraction.text import (
    clean_markdown,
    first_sentences,
    is_boilerplate_line,
    normalize_markdown_spacing,
    normalize_text,
    word_count,
)


def test_normalize_text_collapses_whitespace_and_quotes() -> None:
    assert normalize_text("  Hello\tWorld \u00a0 Next ") == "hello world next"
    assert normalize_text("It\u2019s \u201cfine\u201d \u2014 really") == 'it\'s "fine" - really'


def test_boilerplate_lines_are_detected() -> None:
    assert is_boilerplate_line("We use cookies to improve your experience")
    assert is_boilerplate_line("(c) Acme Inc. All rights reserved")
    assert not is_boilerplate_line("Acme builds developer tools for API teams")


def test_clean_markdown_drops_rules_boilerplate_and_repeats() -> None:
    cleaned = clean_markdown(
        "Acme builds APIs\n---\nAccept all cookies\nRepeated nav\nRepeated nav\nRepeated nav\n"
    )
    assert "Acme builds APIs" in cleaned
    assert "cookies" not in cleaned
    assert "---" not in cleaned
    assert cleaned.count("Repeated nav") == 2


def test_first_sentences_limits_count_and_length() -> None:
    assert first_sentences("One. Two. Three.", limit=2) == "One. Two."
    truncated = first_sentences("word " * 200, limit=1, max_chars=40)
    assert truncated.endswith("...")
    assert len(truncated) <= 43


def test_normalize_markdown_spacing_joins_paragraphs() -> None:
    assert normalize_markdown_spacing("a\n\nb\n\n\nc") == "a b c"
    assert normalize_markdown_spacing("a\r\nb") == "a\nb"


def test_word_count() -> None:
    assert word_count("three simple words") == 3
    assert word_count("") == 0
