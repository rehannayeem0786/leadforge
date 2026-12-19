"""Structured extraction via an LLM, with schema validation and a repair loop."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from pydantic import ValidationError

from leadforge.context import build_context, build_signals_block
from leadforge.extraction.signals import SiteSignals
from leadforge.llm.client import LLMClient, LLMError
from leadforge.llm.prompts import (
    SYSTEM_PROMPT,
    build_repair_prompt,
    build_user_prompt,
    parse_json_object,
)
from leadforge.models import LLMDraft, PageContent

logger = logging.getLogger("leadforge.extract")


@dataclass
class ExtractionResult:
    draft: LLMDraft
    mode: str
    llm_calls: int = 0
    repaired: bool = False
    chars_sent: int = 0
    errors: list[str] = field(default_factory=list)


class LLMExtractor:
    """Asks the model for one JSON object, validates it, and retries on failure."""

    def __init__(self, client: LLMClient, max_repairs: int = 2) -> None:
        self.client = client
        self.max_repairs = max(0, max_repairs)

    async def extract(
        self,
        domain: str,
        pages: list[PageContent],
        signals: SiteSignals,
        *,
        budget_chars: int = 28000,
        page_char_limit: int = 9000,
    ) -> ExtractionResult:
        context, chars_used = build_context(pages, signals, budget_chars, page_char_limit)
        user_prompt = build_user_prompt(domain, context, build_signals_block(signals))

        errors: list[str] = []
        raw = ""
        for attempt in range(self.max_repairs + 1):
            prompt = user_prompt
            if attempt > 0:
                prompt = f"{user_prompt}\n\n{build_repair_prompt(raw, errors[-1])}"
            completion = await self.client.complete_json(SYSTEM_PROMPT, prompt)
            raw = completion.text
            try:
                draft = LLMDraft.model_validate(parse_json_object(raw))
            except (ValueError, ValidationError) as exc:
                error = _summarise_error(exc)
                errors.append(error)
                logger.warning(
                    "%s: model output failed validation (attempt %d/%d): %s",
                    domain,
                    attempt + 1,
                    self.max_repairs + 1,
                    error[:200],
                )
                continue
            return ExtractionResult(
                draft=draft,
                mode=f"llm:{completion.provider}",
                llm_calls=attempt + 1,
                repaired=attempt > 0,
                chars_sent=chars_used,
                errors=errors,
            )
        raise LLMError(
            f"model output failed validation after {self.max_repairs + 1} attempts: {errors[-1] if errors else ''}"
        )


def _summarise_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = []
        for err in exc.errors()[:5]:
            location = ".".join(str(p) for p in err.get("loc", ()))
            parts.append(f"{location}: {err.get('msg')}")
        return "; ".join(parts)[:400]
    return str(exc)[:400]
