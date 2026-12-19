"""Typed data contracts shared by the crawler, extractors, and reporters."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

PageRole = Literal["homepage", "about", "team", "contact", "pricing", "other"]


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Evidence(BaseModel):
    """A supporting quote and the page it came from."""

    url: str = ""
    quote: str = ""
    verified: bool = False


class LeaderDraft(BaseModel):
    """Raw leadership record as produced by an extractor (no bookkeeping)."""

    name: str
    role: str = ""
    linkedin_url: str | None = None
    evidence_quote: str = ""


class Leader(LeaderDraft):
    """Final leadership record with provenance and a per-person confidence."""

    source_url: str | None = None
    evidence: Evidence | None = None
    confidence: float = 0.0
    linkedin_source: str | None = None  # "website" | "search" | None


class ContactPoints(BaseModel):
    emails: list[str] = Field(default_factory=list)
    role_emails: list[str] = Field(default_factory=list)
    phone_numbers: list[str] = Field(default_factory=list)
    linkedin_company_url: str | None = None
    contact_page: str | None = None


class LLMDraft(BaseModel):
    """The extraction target. This schema is what the LLM is asked to fill."""

    company_name: str = ""
    overview: str = ""
    target_audience: str = ""
    industry: str = ""
    hq_location: str = ""
    business_model: str = ""
    employee_range: str = ""
    products: list[str] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    phone_numbers: list[str] = Field(default_factory=list)
    linkedin_company_url: str | None = None
    leadership: list[LeaderDraft] = Field(default_factory=list)
    self_confidence: float = 0.5
    evidence: list[Evidence] = Field(default_factory=list)

    @field_validator("leadership", mode="before")
    @classmethod
    def _coerce_leadership(cls, value: object) -> object:
        """Accept the near-misses models actually emit for ``leadership``.

        A model sometimes writes ``["Jane Doe - CEO"]`` or uses ``title`` /
        ``position`` instead of ``role``. Repairing those here saves a whole
        retry round trip, and every entry is still grounded downstream.
        """
        if not isinstance(value, list):
            return value
        repaired: list[object] = []
        for item in value:
            if isinstance(item, str):
                name, sep, role = item.partition(" - ")
                repaired.append({"name": name.strip(), "role": role.strip() if sep else ""})
            elif isinstance(item, dict):
                role = item.get("role") or item.get("title") or item.get("position") or ""
                repaired.append({**item, "role": role})
            else:
                repaired.append(item)
        return repaired


class PageContent(BaseModel):
    """A cleaned page, ready to be placed in an LLM prompt."""

    url: str
    title: str = ""
    description: str = ""
    role: PageRole = "other"
    markdown: str = ""
    jsonld: list[dict] = Field(default_factory=list)
    via: str = "http"


class SourcePage(BaseModel):
    """Per-page crawl metrics, kept for auditability and cost accounting."""

    url: str
    title: str = ""
    role: PageRole = "other"
    via: str = "http"
    status: int | None = None
    chars_raw: int = 0
    chars_clean: int = 0
    est_tokens: int = 0
    elapsed_ms: int = 0
    score: float = 0.0
    ok: bool = True
    error: str | None = None


class TraceStep(BaseModel):
    """One entry in the agent's execution trace (what it did, and how long)."""

    step: str
    detail: str = ""
    duration_ms: int = 0
    ok: bool = True


class Metrics(BaseModel):
    pages_attempted: int = 0
    pages_ok: int = 0
    chars_scraped: int = 0
    chars_sent: int = 0
    token_savings_pct: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    llm_calls: int = 0
    cost_usd: float = 0.0
    duration_s: float = 0.0
    extraction_mode: str = "heuristic"
    provider: str = "none"
    model: str = ""


class CompanyProfile(BaseModel):
    """Final enrichment record for one domain."""

    domain: str
    website: str = ""
    company_name: str = ""
    overview: str = ""
    target_audience: str = ""
    industry: str = ""
    hq_location: str = ""
    business_model: str = ""
    employee_range: str = ""
    founding_year: str = ""
    products: list[str] = Field(default_factory=list)
    contacts: ContactPoints = Field(default_factory=ContactPoints)
    leadership: list[Leader] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: float = 0.0
    confidence_breakdown: dict[str, float] = Field(default_factory=dict)
    enrichment_sources: list[str] = Field(default_factory=list)
    sources: list[SourcePage] = Field(default_factory=list)
    metrics: Metrics = Field(default_factory=Metrics)
    trace: list[TraceStep] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    fetched_at: datetime = Field(default_factory=_utcnow)
    ok: bool = True

    @property
    def label(self) -> str:
        return self.company_name or self.domain


class RunReport(BaseModel):
    """Everything produced by one CLI invocation."""

    generated_at: datetime = Field(default_factory=_utcnow)
    provider: str = "none"
    model: str = "heuristic"
    targets: list[str] = Field(default_factory=list)
    totals: Metrics = Field(default_factory=Metrics)
    profiles: list[CompanyProfile] = Field(default_factory=list)
