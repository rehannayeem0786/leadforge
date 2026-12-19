"""Environment self-check behind ``leadforge doctor``.

Answers one question before a run: *will this machine produce a real LLM
enrichment, or will it silently fall back to the heuristic?* It verifies the
resolved provider, whether each configured key is accepted by its vendor, the
browser binary, the bundled fixtures and writable output directories. It never
crawls a target and never writes an artefact.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx

from leadforge.config import OPENAI_COMPAT_BASE_URLS, Settings
from leadforge.fixtures import available_domains

STATUS_OK = "ok"
STATUS_WARN = "warn"
STATUS_FAIL = "fail"

#: Timeout for the vendor ``/models`` ping. Kept short: doctor is interactive.
PROBE_TIMEOUT_S = 20.0


@dataclass(slots=True)
class Check:
    """One row of the doctor table."""

    name: str
    status: str
    detail: str


def mask_key(key: str | None) -> str:
    """Show enough of a key to recognise it, never enough to use it."""
    value = (key or "").strip()
    if not value:
        return "(missing)"
    if len(value) <= 12:
        return value[:2] + "..."
    return f"{value[:6]}...{value[-4:]} ({len(value)} chars)"


def _provider_check(settings: Settings) -> Check:
    provider, model, _key, _url = settings.resolve_provider()
    if provider == "none":
        return Check(
            "provider",
            STATUS_WARN,
            "no LLM key configured: extraction will use the deterministic heuristic",
        )
    budget = settings.budget_chars
    if provider == "groq":
        budget = min(budget, settings.groq_budget_chars)
    return Check("provider", STATUS_OK, f"{provider} / {model}, context budget {budget:,} chars")


def _key_checks(settings: Settings, network: bool) -> list[Check]:
    checks: list[Check] = []
    for name in ("groq", "openrouter"):
        key = settings.api_key_for(name)
        if not key:
            checks.append(Check(f"{name} key", STATUS_WARN, "not set (optional)"))
            continue
        checks.append(Check(f"{name} key", STATUS_OK, mask_key(key)))
        if network:
            checks.append(_probe(name, key, settings))
    return checks


def _probe(name: str, key: str, settings: Settings) -> Check:
    """Ask the vendor to list its models: the cheapest way to validate a key."""
    url = f"{OPENAI_COMPAT_BASE_URLS[name]}/models"
    try:
        response = httpx.get(
            url, headers={"Authorization": f"Bearer {key}"}, timeout=PROBE_TIMEOUT_S
        )
    except httpx.HTTPError as exc:
        return Check(f"{name} reachable", STATUS_FAIL, f"{type(exc).__name__}: {exc}"[:180])
    if response.status_code != 200:
        body = " ".join(response.text.split())[:140]
        return Check(f"{name} reachable", STATUS_FAIL, f"HTTP {response.status_code}: {body}")
    try:
        models = [str(item["id"]) for item in response.json().get("data", []) if "id" in item]
    except (ValueError, KeyError, TypeError) as exc:
        return Check(f"{name} reachable", STATUS_FAIL, f"unexpected payload: {exc}"[:180])
    wanted = settings.llm_model
    if wanted and models and wanted not in models:
        return Check(
            f"{name} reachable", STATUS_WARN, f"{len(models)} models, but '{wanted}' is not listed"
        )
    return Check(f"{name} reachable", STATUS_OK, f"{len(models)} models listed")


def _browser_check(settings: Settings) -> Check:
    if not settings.browser_enabled:
        return Check("browser", STATUS_WARN, "BROWSER_ENABLED=false: JS-heavy pages use plain HTTP")
    if importlib.util.find_spec("playwright") is None:
        return Check("browser", STATUS_WARN, "playwright not installed: falling back to HTTP")
    cache = _playwright_cache()
    if cache is None or not any(p.name.startswith("chromium") for p in cache.iterdir()):
        return Check(
            "browser",
            STATUS_WARN,
            "chromium missing: run `python -m playwright install chromium`",
        )
    return Check("browser", STATUS_OK, f"chromium ready ({cache})")


def _playwright_cache() -> Path | None:
    override = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ms-playwright"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches" / "ms-playwright"
    else:
        base = Path.home() / ".cache" / "ms-playwright"
    return base if base.is_dir() else None


def _writable_check(label: str, directory: Path) -> Check:
    probe = directory if directory.exists() else directory.parent
    if probe.exists() and os.access(probe, os.W_OK):
        state = "exists" if directory.exists() else "will be created"
        return Check(label, STATUS_OK, f"{directory} ({state})")
    return Check(label, STATUS_FAIL, f"{directory} is not writable")


def _fixtures_check() -> Check:
    domains = available_domains()
    if not domains:
        return Check("fixtures", STATUS_WARN, "none found: --offline and the tests need them")
    return Check("fixtures", STATUS_OK, f"{len(domains)} bundled: {', '.join(domains)}")


def run_checks(settings: Settings, *, network: bool = True) -> list[Check]:
    """Run every check in display order. ``network=False`` skips vendor pings."""
    checks = [_provider_check(settings)]
    checks.extend(_key_checks(settings, network))
    checks.append(_browser_check(settings))
    checks.append(_fixtures_check())
    checks.append(_writable_check("output dir", Path(settings.output_dir)))
    checks.append(_writable_check("cache dir", Path(settings.cache_dir).parent))
    return checks


def has_failures(checks: list[Check]) -> bool:
    return any(check.status == STATUS_FAIL for check in checks)
