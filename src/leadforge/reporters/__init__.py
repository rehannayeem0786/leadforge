"""Output writers: JSON, CSV, Markdown, HTML dossier and the knowledge graph."""

from __future__ import annotations

from pathlib import Path

from leadforge.models import RunReport
from leadforge.reporters.csv import write_csv
from leadforge.reporters.graph import build_graph, write_graph
from leadforge.reporters.html import write_html
from leadforge.reporters.json import load_report, report_to_dict, write_json
from leadforge.reporters.markdown import write_markdown

__all__ = [
    "build_graph",
    "load_report",
    "report_to_dict",
    "write_all",
    "write_csv",
    "write_graph",
    "write_html",
    "write_json",
    "write_markdown",
]


def write_all(report: RunReport, out_dir: Path | str, *, graph: bool = False) -> dict[str, Path]:
    """Write every artifact into ``out_dir`` and return ``{kind: path}``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for path in (
        write_json(report, out),
        write_markdown(report, out),
        write_html(report, out),
    ):
        written[path.name] = path
    for path in write_csv(report, out):
        written[path.name] = path
    if graph:
        for path in write_graph(build_graph(report), out):
            written[path.name] = path
    return written
