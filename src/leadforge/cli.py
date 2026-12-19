"""Command line interface (Typer).

leadforge run postman.com supabase.com vapi.ai --graph
leadforge run postman.com --offline --no-browser        # fixtures, zero network
leadforge report output/output.json                     # re-print a saved run
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Annotated

import typer
from rich import box
from rich.console import Console
from rich.table import Table

from leadforge import __version__
from leadforge.agent import Enricher
from leadforge.config import VALID_PROVIDERS, Settings
from leadforge.logging_utils import configure_logging
from leadforge.models import RunReport
from leadforge.reporters import load_report, write_all

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
    help="LeadForge: autonomous lead enrichment agent (crawl -> clean -> extract -> verify).",
)
console = Console(highlight=False)


def _build_settings(provider: str | None, model: str | None) -> Settings:
    settings = Settings()
    if provider:
        choice = provider.strip().lower()
        if choice not in VALID_PROVIDERS:
            raise typer.BadParameter(
                f"unknown provider '{provider}' (choose from {', '.join(VALID_PROVIDERS)})",
                param_hint="--provider",
            )
        settings.llm_provider = choice  # type: ignore[assignment]
    if model:
        settings.llm_model = model
    return settings


async def _enrich(
    settings: Settings,
    domains: list[str],
    *,
    offline: bool,
    browser: bool,
    search: bool = True,
) -> RunReport:
    async with Enricher(
        settings,
        offline=offline,
        use_browser=browser and not offline,
        use_search=search and not offline,
    ) as enricher:
        return await enricher.enrich_all(domains)


def _print_summary(report: RunReport) -> None:
    table = Table(title="LeadForge run summary", title_justify="left", box=box.ASCII)
    table.add_column("Domain", style="bold")
    table.add_column("Company")
    table.add_column("Conf", justify="right")
    table.add_column("Emails", justify="right")
    table.add_column("Leads", justify="right")
    table.add_column("Cost", justify="right")
    for profile in report.profiles:
        name = profile.company_name or ("FAILED" if not profile.ok else "-")
        table.add_row(
            profile.domain,
            name,
            f"{profile.confidence:.2f}",
            str(len(profile.contacts.emails)),
            str(len(profile.leadership)),
            f"${profile.metrics.cost_usd:.4f}",
        )
    console.print(table)
    totals = report.totals
    console.print(
        f"[dim]{totals.pages_ok}/{totals.pages_attempted} pages | "
        f"{totals.chars_scraped:,} chars scraped, {totals.chars_sent:,} used for extraction "
        f"({totals.token_savings_pct:.1f}% trimmed) | {totals.llm_calls} LLM calls | "
        f"${totals.cost_usd:.4f} | {totals.duration_s:.1f}s | "
        f"{totals.extraction_mode} via {report.provider}/{report.model}[/dim]"
    )
    for profile in report.profiles:
        if profile.ok:
            continue
        for warning in profile.warnings[:5]:
            console.print(f"[yellow]{profile.domain}[/yellow]: {warning}")


@app.command()
def run(
    domains: Annotated[
        list[str], typer.Argument(help="Company domains, e.g. postman.com supabase.com vapi.ai")
    ],
    graph: Annotated[
        bool, typer.Option("--graph/--no-graph", help="Write graph.json + graph.dot")
    ] = True,
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Replay bundled fixtures: no network, no browser, no LLM"),
    ] = False,
    browser: Annotated[
        bool, typer.Option("--browser/--no-browser", help="Render JS-heavy pages with Playwright")
    ] = True,
    search: Annotated[
        bool,
        typer.Option(
            "--search/--no-search",
            help="Enrich gaps via Tavily/Serper (if keyed) and Wikidata (zero-key)",
        ),
    ] = True,
    quiet: Annotated[
        bool, typer.Option("--quiet", "-q", help="Silence logs and the summary table")
    ] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Debug-level logs")] = False,
    out_dir: Annotated[
        Path | None, typer.Option("--out-dir", help="Directory for output artifacts")
    ] = None,
    provider: Annotated[
        str | None,
        typer.Option(
            "--provider",
            help="auto|groq|openrouter|none (auto = Groq, then OpenRouter, then heuristic)",
        ),
    ] = None,
    model: Annotated[
        str | None, typer.Option("--model", help="Override the provider's default model")
    ] = None,
    json_logs: Annotated[
        bool, typer.Option("--log-json", help="Emit console logs as JSON lines")
    ] = False,
    log_file: Annotated[
        Path | None,
        typer.Option(
            "--log-file", help="JSONL log destination (default: <out-dir>/logs/run.jsonl)"
        ),
    ] = None,
) -> None:
    """Enrich company domains and write JSON / CSV / Markdown / HTML artifacts.

    Exit codes: 0 when every target was enriched, 1 when at least one target failed.
    """
    settings = _build_settings(provider, model)
    out = Path(out_dir) if out_dir is not None else Path(settings.output_dir)
    configure_logging(
        level=settings.log_level,
        verbose=verbose,
        json_logs=json_logs,
        log_file=log_file or (out / "logs" / "run.jsonl"),
        quiet=quiet,
    )
    logger = logging.getLogger("leadforge.cli")
    logger.debug("targets=%s offline=%s browser=%s out=%s", domains, offline, browser, out)

    report = asyncio.run(
        _enrich(settings, domains, offline=offline, browser=browser, search=search)
    )
    try:
        written = write_all(report, out, graph=graph)
    except OSError as exc:
        console.print(f"[red]could not write artifacts to {out}: {exc}[/red]")
        raise typer.Exit(code=1) from exc

    if not quiet:
        _print_summary(report)
        console.print(
            "[dim]artifacts: " + ", ".join(str(path) for path in written.values()) + "[/dim]"
        )

    failed = [profile for profile in report.profiles if not profile.ok]
    if failed:
        logger.error("%d of %d targets failed", len(failed), len(report.profiles))
        raise typer.Exit(code=1)


@app.command()
def doctor(
    network: Annotated[
        bool,
        typer.Option("--network/--no-network", help="Ping each configured vendor's /models"),
    ] = True,
    provider: Annotated[
        str | None,
        typer.Option("--provider", help="Check this provider instead of the one auto-selected"),
    ] = None,
    model: Annotated[
        str | None, typer.Option("--model", help="Check this model instead of the default")
    ] = None,
) -> None:
    """Check keys, provider reachability, browser and fixtures (read-only).

    Exit codes: 0 when nothing failed, 1 when a configured provider or a
    writable directory is broken. A missing key is a warning, not a failure:
    the agent still runs in heuristic mode.
    """
    from leadforge.doctor import STATUS_FAIL, STATUS_OK, STATUS_WARN, has_failures, run_checks

    settings = _build_settings(provider, model)
    checks = run_checks(settings, network=network)
    styles = {STATUS_OK: "green", STATUS_WARN: "yellow", STATUS_FAIL: "red"}
    table = Table(title="LeadForge doctor", title_justify="left", box=box.ASCII)
    table.add_column("Check", style="bold")
    table.add_column("Status")
    table.add_column("Detail")
    for check in checks:
        table.add_row(
            check.name, f"[{styles.get(check.status, 'white')}]{check.status}[/]", check.detail
        )
    console.print(table)
    if has_failures(checks):
        raise typer.Exit(code=1)


@app.command()
def report(
    file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="Path to output.json")],
) -> None:
    """Re-print a saved run report as a summary table."""
    _print_summary(load_report(file))


@app.command()
def serve(
    host: Annotated[str, typer.Option("--host", help="Bind host")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Bind port")] = 8000,
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open the dashboard in your default browser")
    ] = False,
) -> None:
    """Start the LeadForge interactive web dashboard (FastAPI + live SSE streaming)."""
    import threading
    import webbrowser

    import uvicorn

    url = f"http://{host}:{port}"
    console.print(f"[bold]LeadForge UI[/bold] running at [cyan]{url}[/cyan]")
    if open_browser:
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()
    uvicorn.run("leadforge.web.app:app", host=host, port=port, log_level="info")


@app.command()
def version() -> None:
    """Print the installed version."""
    console.print(f"leadforge {__version__}")


if __name__ == "__main__":
    app()
