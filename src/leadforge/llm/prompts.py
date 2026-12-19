"""Prompts and JSON parsing helpers for the extraction step."""

from __future__ import annotations

import json
import re
from typing import Any

from leadforge.models import LLMDraft

SYSTEM_PROMPT = """You are a meticulous go-to-market research analyst. You receive cleaned text \
from a company's public website and turn it into a structured CRM record.

Rules you must follow:
1. Ground every claim in the provided website content. Never invent facts from general \
knowledge, and never guess a person, email, or URL.
2. If a field cannot be answered from the content, return an empty string "" (or an empty list). \
An empty field is always better than a fabricated one.
3. overview: exactly two sentences, at most 55 words, describing what the company does and for whom. \
Write it in plain third person (no marketing adjectives).
4. target_audience: one sentence describing the ideal customer profile, based on the site's own \
wording where possible (e.g. "Backend developers and platform teams building APIs").
5. emails & phone_numbers: only addresses/numbers that literally appear in the content (including tel: links). Prefer generic mailboxes (contact@, sales@, support@, hello@, press@). Never construct or guess an address.
6. products: use clean human-readable product/capability names (e.g. "API Testing", "Postgres Database"), never raw hyphenated URL slugs like "api-testing".
7. leadership: only people whose name AND role are both visible in the content, up to 8 entries. \
Set linkedin_url only when a linkedin.com/in/... URL literally appears in the content and matches \
the person. Put the exact supporting sentence in evidence_quote.
8. LinkedIn URLs must be copied character-for-character from the content.
9. evidence: 2 to 6 short verbatim quotes (max 200 characters each) with the source URL that \
justify overview, target_audience, and emails. Copy plain text verbatim as it appears on the page \
(avoid wrapping quotes in markdown link syntax like [text](mailto:...)).
10. self_confidence: your honest estimate from 0.0 to 1.0 of how complete and well-supported the \
extracted record is.
11. Respond with a single JSON object only. No markdown fences, no commentary."""

EVENT_HINTS = (
    "If a field is not present on the homepage, the about/team/pricing pages usually hold it. "
    "Employee counts and HQ locations are often in JSON-LD organisation data."
)


def build_user_prompt(domain: str, context: str, signals_block: str) -> str:
    schema = json.dumps(LLMDraft.model_json_schema(), separators=(",", ":"))
    return (
        f"TARGET DOMAIN: {domain}\n\n"
        f"=== WEBSITE CONTENT (cleaned markdown, truncated per budget) ===\n{context}\n\n"
        f"=== DETERMINISTIC SIGNALS (verified by regex over the same pages) ===\n{signals_block}\n\n"
        f"=== OUTPUT ===\nReturn ONE JSON object that validates against this JSON Schema:\n{schema}\n\n"
        "Use the deterministic signals to corroborate the content; they are reliable for emails and "
        "URLs. Follow the rules in the system prompt exactly."
    )


def build_repair_prompt(raw_response: str, error: str) -> str:
    return (
        "Your previous response could not be validated.\n"
        f"Validation error: {error}\n\n"
        f"Previous response (truncated):\n{raw_response[:1500]}\n\n"
        "Return the corrected JSON object only. Keep all fields from the schema, use empty "
        "strings/lists for anything you cannot support, and do not add commentary."
    )


def parse_json_object(text: str) -> dict[str, Any]:
    """Best-effort extraction of a JSON object from model output.

    Handles markdown fences, leading prose, and a trailing explanation after the
    closing brace.
    """
    if not text:
        raise ValueError("empty response")
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    if start == -1:
        raise ValueError("no JSON object found in response")
    try:
        parsed, _ = json.JSONDecoder().raw_decode(cleaned[start:])
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc}") from exc
    raise ValueError("JSON root is not an object")
