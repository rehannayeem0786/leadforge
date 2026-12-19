"""Human-readable Markdown digest of a run (``report.md``)."""

from __future__ import annotations

from pathlib import Path

from leadforge.models import CompanyProfile, RunReport


def _cell(value: object) -> str:
    """Make a value safe for a single Markdown table cell."""
    text = str(value or "").replace("\n", " ").replace("|", "\\|").strip()
    return text or "—"


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def _company_section(profile: CompanyProfile) -> list[str]:
    contacts = profile.contacts
    lines = [
        f"## {profile.label}",
        "",
        f"- Website: {profile.website or '—'}",
        f"- Confidence: **{_pct(profile.confidence)}** "
        f"({', '.join(f'{k} {v:.2f}' for k, v in profile.confidence_breakdown.items()) or 'no signals'})",
        f"- Extraction: `{profile.metrics.extraction_mode}` via "
        f"{profile.metrics.provider}/{profile.metrics.model or 'n/a'} · "
        f"{profile.metrics.pages_ok}/{profile.metrics.pages_attempted} pages · "
        f"{profile.metrics.token_savings_pct:.1f}% context saved · "
        f"${profile.metrics.cost_usd:.4f} · {profile.metrics.duration_s:.1f}s",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Overview | {_cell(profile.overview)} |",
        f"| Target audience | {_cell(profile.target_audience)} |",
        f"| Industry | {_cell(profile.industry)} |",
        f"| HQ | {_cell(profile.hq_location)} |",
        f"| Business model | {_cell(profile.business_model)} |",
        f"| Employees | {_cell(profile.employee_range)} |",
        f"| Products | {_cell(', '.join(profile.products))} |",
        f"| Emails | {_cell(', '.join(contacts.emails))} |",
        f"| Role emails | {_cell(', '.join(contacts.role_emails))} |",
        f"| Phones | {_cell(', '.join(contacts.phone_numbers))} |",
        f"| LinkedIn (company) | {_cell(contacts.linkedin_company_url)} |",
        f"| Contact page | {_cell(contacts.contact_page)} |",
        "",
    ]
    if profile.leadership:
        lines += [
            "### Leadership",
            "",
            "| Name | Role | LinkedIn | Confidence | Source |",
            "| --- | --- | --- | --- | --- |",
        ]
        for leader in profile.leadership:
            lines.append(
                f"| {_cell(leader.name)} | {_cell(leader.role)} | {_cell(leader.linkedin_url)} "
                f"| {_pct(leader.confidence)} | {_cell(leader.source_url)} |"
            )
        lines.append("")
    if profile.evidence:
        lines += ["### Evidence", ""]
        for item in profile.evidence:
            mark = "verified" if item.verified else "unverified"
            lines.append(f"- [{mark}] “{_cell(item.quote)}” — {item.url or 'n/a'}")
        lines.append("")
    if profile.sources:
        lines += [
            "### Pages read",
            "",
            "| URL | Role | Via | Clean chars | Est. tokens |",
            "| --- | --- | --- | --- | --- |",
        ]
        for source in profile.sources:
            state = "" if source.ok else f" (failed: {source.error})"
            lines.append(
                f"| {source.url}{state} | {source.role} | {source.via} "
                f"| {source.chars_clean} | {source.est_tokens} |"
            )
        lines.append("")
    if profile.warnings:
        lines += ["### Warnings", ""]
        lines += [f"- {warning}" for warning in profile.warnings]
        lines.append("")
    return lines


def render_markdown(report: RunReport) -> str:
    totals = report.totals
    lines = [
        "# LeadForge run report",
        "",
        f"Generated {report.generated_at:%Y-%m-%d %H:%M UTC} · provider `{report.provider}` · "
        f"model `{report.model}` · mode `{totals.extraction_mode}`",
        "",
        "| Domain | Company | Confidence | Emails | Leaders | Cost |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for profile in report.profiles:
        lines.append(
            f"| {profile.domain} | {_cell(profile.company_name)} | {_pct(profile.confidence)} "
            f"| {len(profile.contacts.emails)} | {len(profile.leadership)} | ${profile.metrics.cost_usd:.4f} |"
        )
    lines += [
        "",
        f"Totals: {totals.pages_ok}/{totals.pages_attempted} pages read · "
        f"{totals.chars_scraped:,} chars scraped → {totals.chars_sent:,} sent "
        f"({totals.token_savings_pct:.1f}% saved) · {totals.llm_calls} LLM calls · "
        f"${totals.cost_usd:.4f} · {totals.duration_s:.1f}s",
        "",
    ]
    for profile in report.profiles:
        lines += _company_section(profile)
    return "\n".join(lines).rstrip() + "\n"


def write_markdown(report: RunReport, out_dir: Path | str) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "report.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    return path
