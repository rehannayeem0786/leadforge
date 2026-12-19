"""Every output writer, driven by one real offline run (see conftest.offline_report)."""

from __future__ import annotations

from pathlib import Path

from leadforge.models import RunReport
from leadforge.reporters import (
    build_graph,
    load_report,
    write_all,
    write_csv,
    write_graph,
    write_html,
    write_json,
    write_markdown,
)

EXPECTED_FILES = {
    "output.json",
    "output.csv",
    "people.csv",
    "report.md",
    "dossier.html",
    "graph.json",
    "graph.dot",
}


def test_write_all_produces_every_artifact(offline_report: RunReport, tmp_path: Path) -> None:
    written = write_all(offline_report, tmp_path, graph=True)
    assert set(written) == EXPECTED_FILES
    for path in written.values():
        assert path.exists()
        assert path.stat().st_size > 0


def test_write_all_without_graph_skips_graph_files(
    offline_report: RunReport, tmp_path: Path
) -> None:
    written = write_all(offline_report, tmp_path, graph=False)
    assert not any(name.startswith("graph.") for name in written)


def test_json_roundtrip_preserves_the_run(offline_report: RunReport, tmp_path: Path) -> None:
    loaded = load_report(write_json(offline_report, tmp_path))
    assert [p.domain for p in loaded.profiles] == [p.domain for p in offline_report.profiles]
    assert loaded.profiles[0].company_name == offline_report.profiles[0].company_name
    assert loaded.totals.pages_ok == offline_report.totals.pages_ok
    assert loaded.profiles[0].leadership[0].model_dump() == (
        offline_report.profiles[0].leadership[0].model_dump()
    )


def test_markdown_and_html_contain_headline_facts(
    offline_report: RunReport, tmp_path: Path
) -> None:
    markdown = write_markdown(offline_report, tmp_path).read_text(encoding="utf-8")
    html = write_html(offline_report, tmp_path).read_text(encoding="utf-8")
    assert markdown.startswith("# LeadForge run report")
    assert "Postman" in markdown and "Abhinav Asthana" in markdown
    assert html.lstrip().lower().startswith("<!doctype html")
    assert "Abhinav Asthana" in html


def test_csv_files_have_one_row_per_company_and_person(
    offline_report: RunReport, tmp_path: Path
) -> None:
    leads_path, people_path = write_csv(offline_report, tmp_path)
    leads = leads_path.read_text(encoding="utf-8").strip().splitlines()
    people = people_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(leads) == 1 + len(offline_report.profiles)
    assert leads[0].startswith("domain,website,company_name")
    expected_people = sum(len(profile.leadership) for profile in offline_report.profiles)
    assert len(people) == 1 + expected_people
    assert people[0].startswith("domain,company_name,name,role")


def test_graph_has_company_person_and_edge_metadata(offline_report: RunReport) -> None:
    graph = build_graph(offline_report)
    assert graph.has_node("company:postman-com")
    assert any(data.get("type") == "person" for _, data in graph.nodes(data=True))
    assert graph.number_of_edges() > 0
    assert all(data.get("relation") for *_, data in graph.edges(data=True))


def test_graph_writer_emits_json_and_dot(offline_report: RunReport, tmp_path: Path) -> None:
    json_path, dot_path = write_graph(build_graph(offline_report), tmp_path)
    assert json_path.name == "graph.json" and dot_path.name == "graph.dot"
    assert '"nodes"' in json_path.read_text(encoding="utf-8")
    assert dot_path.read_text(encoding="utf-8").lstrip().startswith("digraph")
