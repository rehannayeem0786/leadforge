"""End-to-end offline enrichment: fixtures in, verified profile out."""

from __future__ import annotations

import json

from leadforge.agent import Enricher, _too_large, normalize_domain
from leadforge.config import Settings
from leadforge.llm.client import Completion, LLMError

DRAFT_JSON = json.dumps(
    {
        "company_name": "Vapi",
        "overview": "Vapi lets developers build voice AI agents.",
        "target_audience": "Developers and enterprises",
        "industry": "Voice AI",
        "hq_location": "San Francisco, CA, US",
        "business_model": "Usage-based SaaS",
        "products": ["Voice AI platform"],
        "emails": [],
        "phone_numbers": [],
        "leadership": [],
        "self_confidence": 0.7,
        "evidence": [],
    }
)


class FakeGroqClient:
    """Stands in for LLMClient: rejects the first (large) prompt, accepts the smaller one."""

    provider = "groq"
    model = "fake-model"

    def __init__(self, fail_first: bool = False, payload: str = DRAFT_JSON) -> None:
        self.prompts: list[str] = []
        self.fail_first = fail_first
        self.payload = payload

    async def close(self) -> None:
        return None

    async def complete_json(self, system: str, user: str) -> Completion:
        self.prompts.append(user)
        if self.fail_first and len(self.prompts) == 1:
            raise LLMError(
                "groq HTTP 413: Request too large for model on tokens per minute (TPM): Limit 8000"
            )
        return Completion(
            text=self.payload, tokens_in=900, tokens_out=120, provider="groq", model="fake-model"
        )


def test_normalize_domain_accepts_urls_and_bare_hosts() -> None:
    assert normalize_domain("https://www.Postman.com/docs?x=1") == "postman.com"
    assert normalize_domain("vapi.ai") == "vapi.ai"
    assert normalize_domain("HTTP://Acme.io/") == "acme.io"
    assert normalize_domain("") == ""


async def test_offline_run_completes_without_network_or_llm() -> None:
    settings = Settings(_env_file=None, groq_api_key=None, openrouter_api_key=None)
    async with Enricher(settings, offline=True, use_browser=False) as enricher:
        report = await enricher.enrich_all(["postman.com", "Vapi.ai"])

    assert [profile.domain for profile in report.profiles] == ["postman.com", "vapi.ai"]
    assert all(profile.ok for profile in report.profiles)
    assert (report.provider, report.model) == ("none", "heuristic")
    assert report.totals.llm_calls == 0
    assert report.totals.cost_usd == 0.0
    assert report.totals.pages_ok == 9  # 5 Postman pages + 4 Vapi pages

    postman = report.profiles[0]
    assert postman.company_name == "Postman"
    assert postman.confidence > 0.6
    assert postman.contacts.emails
    assert postman.leadership
    assert all(source.via == "fixture" for source in postman.sources)
    assert {step.step for step in postman.trace} >= {"load_fixture", "signals", "extract", "verify"}


async def test_missing_fixture_fails_softly() -> None:
    settings = Settings(_env_file=None, groq_api_key=None, openrouter_api_key=None)
    async with Enricher(settings, offline=True, use_browser=False) as enricher:
        profile = await enricher.enrich("no-such-company.example")

    assert profile.ok is False
    assert profile.warnings
    assert profile.metrics.extraction_mode == "none"


def test_too_large_classifies_rate_limit_and_size_errors() -> None:
    assert _too_large(LLMError("groq HTTP 413: Request too large for model")) is True
    assert _too_large(LLMError("error: context length exceeded")) is True
    assert _too_large(LLMError("groq HTTP 401: invalid api key")) is False


async def test_oversized_prompt_is_retried_with_a_smaller_budget() -> None:
    settings = Settings(_env_file=None, groq_api_key=None, openrouter_api_key=None)
    fake = FakeGroqClient()
    budgets: list[int | None] = []

    async with Enricher(settings, offline=True, use_browser=False) as enricher:
        enricher.client = fake  # type: ignore[assignment]
        original = enricher._extract

        async def spy(domain, pages, signals, budget_chars=None):  # type: ignore[no-untyped-def]
            budgets.append(budget_chars)
            if len(budgets) == 1:
                raise LLMError("groq HTTP 413: Request too large ... tokens per minute (TPM)")
            return await original(domain, pages, signals, budget_chars=budget_chars)

        enricher._extract = spy  # type: ignore[method-assign]
        profile = await enricher.enrich("vapi.ai")

    assert budgets == [None, max(4000, min(settings.budget_chars, settings.groq_budget_chars) // 3)]
    assert profile.metrics.extraction_mode == "llm:groq"
    assert any("retried with" in warning for warning in profile.warnings)
    assert profile.company_name == "Vapi"


async def test_groq_prompts_are_sized_for_the_free_tier() -> None:
    settings = Settings(_env_file=None, groq_api_key=None, openrouter_api_key=None)
    async with Enricher(settings, offline=True, use_browser=False) as enricher:
        enricher.client = FakeGroqClient()  # type: ignore[assignment]
        assert enricher._effective_budget() == settings.groq_budget_chars
        assert enricher._effective_budget(3000) == 3000
        enricher.client = None
        assert enricher._effective_budget() == settings.budget_chars


async def test_blank_fields_are_backfilled_from_the_heuristic() -> None:
    """Groq leaves soft fields empty; the deterministic extractor fills them."""
    blank = json.dumps(
        {
            "company_name": "Vapi",
            "overview": "Vapi lets developers build voice AI agents.",
            "self_confidence": 0.7,
        }
    )
    settings = Settings(_env_file=None, groq_api_key=None, openrouter_api_key=None)
    async with Enricher(settings, offline=True, use_browser=False) as enricher:
        enricher.client = FakeGroqClient(payload=blank)  # type: ignore[assignment]
        profile = await enricher.enrich("vapi.ai")

    assert profile.industry.lower().startswith("voice ai")
    assert profile.business_model
    assert any("deterministic signals" in warning for warning in profile.warnings)


async def test_leadership_is_topped_up_when_the_model_omits_people() -> None:
    blank = json.dumps(
        {
            "company_name": "Postman",
            "overview": "Postman is an API platform.",
            "self_confidence": 0.7,
        }
    )
    settings = Settings(_env_file=None, groq_api_key=None, openrouter_api_key=None)
    async with Enricher(settings, offline=True, use_browser=False) as enricher:
        enricher.client = FakeGroqClient(payload=blank)  # type: ignore[assignment]
        profile = await enricher.enrich("postman.com")

    assert "Abhinav Asthana" in {leader.name for leader in profile.leadership}
    assert any("topped up" in warning for warning in profile.warnings)
