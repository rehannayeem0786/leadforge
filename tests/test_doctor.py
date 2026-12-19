"""``leadforge doctor``: environment checks that never touch the network."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from leadforge import doctor
from leadforge.cli import app
from leadforge.config import Settings
from leadforge.doctor import STATUS_FAIL, STATUS_OK, STATUS_WARN, has_failures, mask_key, run_checks

runner = CliRunner()


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "groq_api_key": None,
        "openrouter_api_key": None,
        "output_dir": tmp_path / "out",
        "cache_dir": tmp_path / "cache" / "pages",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_mask_key_never_prints_the_whole_secret() -> None:
    masked = mask_key("gsk_" + "a" * 52)
    assert masked.startswith("gsk_aa")
    assert "a" * 52 not in masked
    assert mask_key(None) == "(missing)"
    assert mask_key("short") == "sh..."


def test_without_keys_doctor_warns_instead_of_failing(tmp_path: Path) -> None:
    checks = {check.name: check for check in run_checks(_settings(tmp_path), network=False)}
    assert checks["provider"].status == STATUS_WARN
    assert "heuristic" in checks["provider"].detail
    assert checks["groq key"].status == STATUS_WARN
    assert checks["fixtures"].status == STATUS_OK
    assert not has_failures(list(checks.values()))


def test_configured_key_is_reported_masked_and_sized(tmp_path: Path) -> None:
    settings = _settings(tmp_path, groq_api_key="gsk_" + "b" * 52)
    checks = {check.name: check for check in run_checks(settings, network=False)}
    assert checks["provider"].status == STATUS_OK
    assert checks["provider"].detail.startswith("groq / openai/gpt-oss-120b")
    assert checks["provider"].detail.endswith(f"{settings.groq_budget_chars:,} chars")
    assert checks["groq key"].status == STATUS_OK
    assert "b" * 52 not in checks["groq key"].detail


def test_provider_ping_reports_http_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeResponse:
        status_code = 401
        text = '{"error":"invalid api key"}'

    monkeypatch.setattr(doctor.httpx, "get", lambda *a, **k: FakeResponse())
    check = doctor._probe("groq", "gsk_x", _settings(tmp_path))
    assert check.status == STATUS_FAIL
    assert "401" in check.detail


def test_cli_doctor_runs_without_network() -> None:
    result = runner.invoke(app, ["doctor", "--no-network"])
    assert result.exit_code == 0, result.output
    assert "LeadForge doctor" in result.output
