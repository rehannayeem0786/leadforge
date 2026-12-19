"""Spreadsheet-friendly output: one row per company plus one row per leader."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from leadforge.models import CompanyProfile, RunReport

LEAD_COLUMNS = [
    "domain",
    "website",
    "company_name",
    "overview",
    "target_audience",
    "industry",
    "hq_location",
    "business_model",
    "employee_range",
    "products",
    "emails",
    "role_emails",
    "phone_numbers",
    "linkedin_company_url",
    "contact_page",
    "leadership",
    "confidence",
    "ok",
    "extraction_mode",
    "pages_ok",
    "pages_attempted",
    "llm_calls",
    "cost_usd",
    "duration_s",
    "warnings",
]

PEOPLE_COLUMNS = [
    "domain",
    "company_name",
    "name",
    "role",
    "linkedin_url",
    "linkedin_source",
    "confidence",
    "source_url",
    "evidence_quote",
]


def _joined(values: list[str], sep: str = "; ") -> str:
    return sep.join(value for value in values if value)


def _lead_row(profile: CompanyProfile) -> dict[str, Any]:
    contacts = profile.contacts
    return {
        "domain": profile.domain,
        "website": profile.website,
        "company_name": profile.company_name,
        "overview": profile.overview,
        "target_audience": profile.target_audience,
        "industry": profile.industry,
        "hq_location": profile.hq_location,
        "business_model": profile.business_model,
        "employee_range": profile.employee_range,
        "products": _joined(profile.products),
        "emails": _joined(contacts.emails),
        "role_emails": _joined(contacts.role_emails),
        "phone_numbers": _joined(contacts.phone_numbers),
        "linkedin_company_url": contacts.linkedin_company_url or "",
        "contact_page": contacts.contact_page or "",
        "leadership": _joined([f"{leader.name} ({leader.role})" for leader in profile.leadership]),
        "confidence": profile.confidence,
        "ok": profile.ok,
        "extraction_mode": profile.metrics.extraction_mode,
        "pages_ok": profile.metrics.pages_ok,
        "pages_attempted": profile.metrics.pages_attempted,
        "llm_calls": profile.metrics.llm_calls,
        "cost_usd": profile.metrics.cost_usd,
        "duration_s": profile.metrics.duration_s,
        "warnings": _joined(profile.warnings),
    }


def _people_rows(profile: CompanyProfile) -> list[dict[str, Any]]:
    return [
        {
            "domain": profile.domain,
            "company_name": profile.company_name,
            "name": leader.name,
            "role": leader.role,
            "linkedin_url": leader.linkedin_url or "",
            "linkedin_source": leader.linkedin_source or "",
            "confidence": leader.confidence,
            "source_url": leader.source_url or "",
            "evidence_quote": leader.evidence_quote,
        }
        for leader in profile.leadership
    ]


def _write(path: Path, columns: list[str], rows: list[dict[str, Any]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return path


def write_csv(report: RunReport, out_dir: Path | str) -> list[Path]:
    """Write ``output.csv`` (companies) and ``people.csv`` (leadership rows)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    leads = _write(out / "output.csv", LEAD_COLUMNS, [_lead_row(p) for p in report.profiles])
    people_rows = [row for profile in report.profiles for row in _people_rows(profile)]
    people = _write(out / "people.csv", PEOPLE_COLUMNS, people_rows)
    return [leads, people]
