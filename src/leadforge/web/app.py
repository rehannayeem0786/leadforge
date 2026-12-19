"""FastAPI server powering the LeadForge interactive dashboard.

Endpoints:
    GET  /                     Single-page dashboard UI (zero CDN deps)
    GET  /api/health           Configured providers, search & browser readiness
    GET  /api/report           Current RunReport (from output/output.json)
    GET  /api/graph            Node-link knowledge graph for the current report
    GET  /api/runs             List saved run snapshots (latest + output/runs/)
    GET  /api/runs/{run_id}    Load a specific saved run snapshot
    POST /api/runs/stream      Stream a live enrichment run via SSE
    GET  /api/artifacts/{name} Download generated JSON/CSV/MD/HTML/graph files
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from leadforge import __version__
from leadforge.agent import Enricher, normalize_domain
from leadforge.config import VALID_PROVIDERS, Settings
from leadforge.models import RunReport
from leadforge.reporters import load_report, write_all
from leadforge.reporters.graph import build_graph, graph_to_dict

STATIC_DIR = Path(__file__).parent / "static"
ALLOWED_ARTIFACTS = {
    "output.json": "application/json",
    "output.csv": "text/csv; charset=utf-8",
    "people.csv": "text/csv; charset=utf-8",
    "report.md": "text/markdown; charset=utf-8",
    "dossier.html": "text/html; charset=utf-8",
    "graph.json": "application/json",
    "graph.dot": "text/vnd.graphviz; charset=utf-8",
}
SAFE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,80}$")


class RunRequest(BaseModel):
    domains: list[str] = Field(..., min_length=1, max_length=10)
    provider: str | None = None
    model: str | None = None
    offline: bool = False
    browser: bool = True
    search: bool = True


def _output_dir() -> Path:
    return Path(Settings().output_dir)


def _runs_dir() -> Path:
    return _output_dir() / "runs"


def _save_snapshot(report: RunReport) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    slug = "-".join(d.split(".")[0] for d in report.targets[:3]) or "run"
    run_id = f"{stamp}_{re.sub(r'[^a-z0-9-]', '', slug.lower())}"
    runs_dir = _runs_dir()
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f"{run_id}.json"
    path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return run_id


def _load_current_report() -> RunReport | None:
    path = _output_dir() / "output.json"
    if not path.exists():
        return None
    try:
        return load_report(path)
    except Exception:  # noqa: BLE001
        return None


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app() -> FastAPI:
    app = FastAPI(
        title="LeadForge API",
        version=__version__,
        description="Autonomous lead enrichment pipeline with evidence verification and live streaming.",
    )
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        html_path = STATIC_DIR / "index.html"
        if not html_path.exists():
            raise HTTPException(status_code=500, detail="Dashboard assets missing")
        return HTMLResponse(html_path.read_text(encoding="utf-8"))

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        settings = Settings()
        providers = [
            {"provider": name, "model": model} for name, model, _, _ in settings.resolve_providers()
        ]
        primary = providers[0] if providers else {"provider": "none", "model": "heuristic"}
        search_backend = (
            "tavily"
            if settings.tavily_api_key
            else ("serper" if settings.serper_api_key else "wikidata")
        )
        has_report = (_output_dir() / "output.json").exists()
        return {
            "status": "ok",
            "version": __version__,
            "primary_provider": primary["provider"],
            "primary_model": primary["model"],
            "provider_chain": providers,
            "search_backend": search_backend,
            "browser_enabled": settings.browser_enabled,
            "has_report": has_report,
            "valid_providers": list(VALID_PROVIDERS),
        }

    @app.get("/api/report")
    async def get_report() -> JSONResponse:
        report = _load_current_report()
        if report is None:
            raise HTTPException(status_code=404, detail="No report found in output/output.json")
        return JSONResponse(
            {
                "run_id": "latest",
                "report": report.model_dump(mode="json"),
                "graph": graph_to_dict(build_graph(report)),
            }
        )

    @app.get("/api/graph")
    async def get_graph() -> JSONResponse:
        report = _load_current_report()
        if report is None:
            raise HTTPException(status_code=404, detail="No report found")
        return JSONResponse(graph_to_dict(build_graph(report)))

    @app.get("/api/runs")
    async def list_runs() -> dict[str, Any]:
        runs: list[dict[str, Any]] = []
        latest = _load_current_report()
        if latest is not None:
            runs.append(
                {
                    "run_id": "latest",
                    "generated_at": latest.generated_at.isoformat(),
                    "targets": latest.targets,
                    "provider": latest.provider,
                    "model": latest.model,
                    "cost_usd": latest.totals.cost_usd,
                    "token_savings_pct": latest.totals.token_savings_pct,
                    "avg_confidence": round(
                        sum(p.confidence for p in latest.profiles) / max(len(latest.profiles), 1), 3
                    ),
                    "count": len(latest.profiles),
                }
            )
        runs_dir = _runs_dir()
        if runs_dir.exists():
            for path in sorted(runs_dir.glob("*.json"), reverse=True)[:20]:
                try:
                    snap = load_report(path)
                except Exception:  # noqa: BLE001
                    continue
                runs.append(
                    {
                        "run_id": path.stem,
                        "generated_at": snap.generated_at.isoformat(),
                        "targets": snap.targets,
                        "provider": snap.provider,
                        "model": snap.model,
                        "cost_usd": snap.totals.cost_usd,
                        "token_savings_pct": snap.totals.token_savings_pct,
                        "avg_confidence": round(
                            sum(p.confidence for p in snap.profiles) / max(len(snap.profiles), 1), 3
                        ),
                        "count": len(snap.profiles),
                    }
                )
        return {"runs": runs}

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str) -> JSONResponse:
        if run_id == "latest":
            return await get_report()
        if not SAFE_RUN_ID_RE.match(run_id):
            raise HTTPException(status_code=400, detail="Invalid run id")
        path = _runs_dir() / f"{run_id}.json"
        if not path.exists():
            raise HTTPException(status_code=404, detail="Run not found")
        report = load_report(path)
        return JSONResponse(
            {
                "run_id": run_id,
                "report": report.model_dump(mode="json"),
                "graph": graph_to_dict(build_graph(report)),
            }
        )

    @app.get("/api/artifacts/{name}")
    async def download_artifact(name: str) -> FileResponse:
        media = ALLOWED_ARTIFACTS.get(name)
        if media is None:
            raise HTTPException(status_code=404, detail="Unknown artifact")
        path = _output_dir() / name
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Artifact '{name}' not generated yet")
        return FileResponse(path, media_type=media, filename=name)

    @app.post("/api/runs/stream")
    async def stream_run(req: RunRequest) -> StreamingResponse:
        domains: list[str] = []
        for raw in req.domains:
            norm = normalize_domain(raw)
            if norm and norm not in domains:
                domains.append(norm)
        if not domains:
            raise HTTPException(status_code=400, detail="Provide at least one valid domain")

        settings = Settings()
        if req.provider:
            choice = req.provider.strip().lower()
            if choice not in VALID_PROVIDERS:
                raise HTTPException(status_code=400, detail=f"Unknown provider '{req.provider}'")
            settings.llm_provider = choice  # type: ignore[assignment]
        if req.model:
            settings.llm_model = req.model.strip()

        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        def emit(payload: dict[str, Any]) -> None:
            event_name = str(payload.pop("event", "step"))
            queue.put_nowait((event_name, payload))

        async def worker() -> None:
            try:
                async with Enricher(
                    settings,
                    offline=req.offline,
                    use_browser=req.browser and not req.offline,
                    use_search=req.search and not req.offline,
                    on_event=emit,
                ) as enricher:
                    provider_chain = (
                        []
                        if req.offline
                        else [
                            {"provider": c.provider, "model": c.model}
                            for c in (
                                [enricher.client, *enricher.fallback_clients]
                                if enricher.client
                                else []
                            )
                        ]
                    )
                    queue.put_nowait(
                        (
                            "run_start",
                            {
                                "domains": domains,
                                "provider": enricher.provider,
                                "model": enricher.model,
                                "provider_chain": provider_chain,
                                "offline": req.offline,
                                "search": enricher.use_search,
                            },
                        )
                    )
                    report = await enricher.enrich_all(domains)
                out_dir = _output_dir()
                write_all(report, out_dir, graph=True)
                run_id = _save_snapshot(report)
                queue.put_nowait(
                    (
                        "run_done",
                        {
                            "run_id": run_id,
                            "report": report.model_dump(mode="json"),
                            "graph": graph_to_dict(build_graph(report)),
                        },
                    )
                )
            except Exception as exc:  # noqa: BLE001
                queue.put_nowait(("run_error", {"error": f"{type(exc).__name__}: {exc}"}))
            finally:
                queue.put_nowait(None)

        async def event_gen():
            task = asyncio.create_task(worker())
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    name, payload = item
                    yield _sse(name, payload)
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


app = create_app()
