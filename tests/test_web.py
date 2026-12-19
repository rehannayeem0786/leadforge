"""Smoke tests for the FastAPI dashboard backend."""

from __future__ import annotations

from fastapi.testclient import TestClient

from leadforge.web.app import create_app


def test_web_index_and_health() -> None:
    client = TestClient(create_app())
    home = client.get("/")
    assert home.status_code == 200
    assert "LeadForge" in home.text

    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert "provider_chain" in body


def test_web_rejects_path_traversal_artifacts_and_runs() -> None:
    client = TestClient(create_app())
    assert client.get("/api/artifacts/../../pyproject.toml").status_code == 404
    assert client.get("/api/artifacts/unknown.exe").status_code == 404
    assert client.get("/api/runs/bad!id").status_code == 400


def test_web_offline_sse_stream(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("leadforge.web.app._output_dir", lambda: tmp_path)
    client = TestClient(create_app())
    resp = client.post(
        "/api/runs/stream",
        json={
            "domains": ["postman.com"],
            "provider": "none",
            "offline": True,
            "browser": False,
            "search": False,
        },
    )
    assert resp.status_code == 200
    text = resp.text
    assert "event: run_start" in text
    assert "event: domain_done" in text
    assert "event: run_done" in text
    assert (tmp_path / "output.json").exists()
