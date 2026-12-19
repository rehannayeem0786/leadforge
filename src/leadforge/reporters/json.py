"""The canonical JSON artifact (``output.json``) and its loader."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from leadforge.models import RunReport

FILENAME = "output.json"


def report_to_dict(report: RunReport) -> dict[str, Any]:
    """Plain-JSON view of a run report (datetimes become ISO-8601 strings)."""
    return report.model_dump(mode="json")


def write_json(report: RunReport, out_dir: Path | str) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / FILENAME
    path.write_text(
        json.dumps(report_to_dict(report), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


def load_report(path: Path | str) -> RunReport:
    """Read a run report written by :func:`write_json` (or by an older run)."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return RunReport.model_validate(payload)
