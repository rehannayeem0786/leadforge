"""Schema tolerance: the near-misses models emit are repaired, not retried."""

from __future__ import annotations

from leadforge.models import LLMDraft


def test_leadership_accepts_strings_and_alternate_role_keys() -> None:
    draft = LLMDraft.model_validate(
        {
            "leadership": [
                "Jane Doe - Chief Executive Officer",
                {"name": "John Roe", "title": "CTO"},
                {"name": "Ann Poe", "position": "VP of Sales"},
                {"name": "Bob Moe", "role": "Founder"},
            ]
        }
    )
    assert [(leader.name, leader.role) for leader in draft.leadership] == [
        ("Jane Doe", "Chief Executive Officer"),
        ("John Roe", "CTO"),
        ("Ann Poe", "VP of Sales"),
        ("Bob Moe", "Founder"),
    ]


def test_leadership_string_without_a_role_still_parses() -> None:
    draft = LLMDraft.model_validate({"leadership": ["Jane Doe"]})
    assert draft.leadership[0].name == "Jane Doe"
    assert draft.leadership[0].role == ""
