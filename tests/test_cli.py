"""CLI behaviour via Typer's in-process runner (offline mode only)."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from leadforge.cli import app

runner = CliRunner()


def test_offline_run_writes_artifacts_and_exits_zero(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        [
            "run",
            "postman.com",
            "supabase.com",
            "vapi.ai",
            "--offline",
            "--no-browser",
            "--no-graph",
            "--quiet",
            "--out-dir",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    for name in ("output.json", "output.csv", "people.csv", "report.md", "dossier.html"):
        assert (tmp_path / name).exists(), name
    assert not (tmp_path / "graph.json").exists()


def test_graph_flag_can_be_enabled(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["run", "vapi.ai", "--offline", "--no-browser", "--quiet", "--out-dir", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "graph.json").exists()


def test_report_command_replays_a_saved_run(tmp_path: Path) -> None:
    runner.invoke(
        app,
        ["run", "vapi.ai", "--offline", "--no-browser", "--quiet", "--out-dir", str(tmp_path)],
    )
    result = runner.invoke(app, ["report", str(tmp_path / "output.json")])
    assert result.exit_code == 0, result.output
    assert "Vapi" in result.output


def test_unknown_target_exits_one_but_still_writes_a_report(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        [
            "run",
            "no-such-lead.example",
            "--offline",
            "--no-browser",
            "--quiet",
            "--out-dir",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 1
    assert (tmp_path / "output.json").exists()


def test_unsupported_provider_is_a_usage_error(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["run", "vapi.ai", "--provider", "openai", "--offline", "--out-dir", str(tmp_path)],
    )
    assert result.exit_code == 2
    assert "openai" in result.output


def test_help_lists_only_the_supported_providers() -> None:
    result = runner.invoke(app, ["run", "--help"])
    assert result.exit_code == 0, result.output
    assert "groq" in result.output and "openrouter" in result.output
    for retired in ("anthropic", "gemini", "ollama"):
        assert retired not in result.output
