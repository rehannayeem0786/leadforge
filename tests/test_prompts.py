"""Prompt building and defensive JSON parsing of LLM output."""

from __future__ import annotations

import json

import pytest

from leadforge.llm.prompts import (
    SYSTEM_PROMPT,
    build_repair_prompt,
    build_user_prompt,
    parse_json_object,
)


def test_parse_json_object_accepts_plain_json() -> None:
    assert parse_json_object('{"company_name": "Acme"}') == {"company_name": "Acme"}


def test_parse_json_object_unwraps_markdown_fences() -> None:
    text = '```json\n{"company_name": "Acme", "emails": []}\n```'
    assert parse_json_object(text) == {"company_name": "Acme", "emails": []}


def test_parse_json_object_ignores_prose_around_the_object() -> None:
    text = 'Sure, here is the result:\n{"company_name": "Acme"}\nHope this helps!'
    assert parse_json_object(text) == {"company_name": "Acme"}


@pytest.mark.parametrize("bad", ["", "   ", "no json at all", "[1, 2, 3]"])
def test_parse_json_object_rejects_non_objects(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_json_object(bad)


def test_user_prompt_embeds_context_signals_and_schema() -> None:
    prompt = build_user_prompt("acme.com", "Acme builds APIs.", "emails: sales@acme.com")
    assert "TARGET DOMAIN: acme.com" in prompt
    assert "Acme builds APIs." in prompt
    assert "sales@acme.com" in prompt
    assert '"company_name"' in prompt  # JSON schema of LLMDraft is inlined


def test_system_prompt_and_repair_prompt_are_non_empty() -> None:
    assert "JSON" in SYSTEM_PROMPT
    repair = build_repair_prompt('{"bad": ', "invalid JSON")
    assert "invalid JSON" in repair
    assert '{"bad": ' in repair


def test_schema_is_valid_json() -> None:
    from leadforge.models import LLMDraft

    schema = LLMDraft.model_json_schema()
    assert json.loads(json.dumps(schema))["title"] == "LLMDraft"
