"""Knowledge graph of a run: companies, the people leading them, their products.

Written as JSON (node-link) and Graphviz DOT so it can be loaded by any graph
tool or opened in Graphviz / VS Code. Built only when ``--graph`` is passed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import networkx as nx

from leadforge.models import RunReport

NODE_COLORS = {
    "company": "#4f46e5",
    "person": "#0e9384",
    "industry": "#b54708",
    "product": "#667085",
    "contact": "#026aa2",
}


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "unknown"


def _node_id(kind: str, value: str) -> str:
    return f"{kind}:{_slug(value)}"


def build_graph(report: RunReport) -> nx.MultiDiGraph:
    """Create the company/person/product graph for ``report``."""
    graph = nx.MultiDiGraph(name="leadforge")
    graph.graph.update(
        {
            "generated_at": report.generated_at.isoformat(),
            "provider": report.provider,
            "model": report.model,
            "mode": report.totals.extraction_mode,
        }
    )
    for profile in report.profiles:
        company = _node_id("company", profile.domain)
        graph.add_node(
            company,
            type="company",
            label=profile.label,
            domain=profile.domain,
            website=profile.website,
            confidence=profile.confidence,
            industry=profile.industry,
            hq=profile.hq_location,
            business_model=profile.business_model,
        )
        if profile.industry:
            industry = _node_id("industry", profile.industry)
            graph.add_node(industry, type="industry", label=profile.industry)
            graph.add_edge(company, industry, relation="operates_in")
        for product in profile.products:
            product_node = _node_id("product", f"{profile.domain}:{product}")
            graph.add_node(product_node, type="product", label=product, domain=profile.domain)
            graph.add_edge(company, product_node, relation="offers")
        for leader in profile.leadership:
            person = _node_id("person", leader.name)
            graph.add_node(
                person,
                type="person",
                label=leader.name,
                role=leader.role,
                linkedin=leader.linkedin_url or "",
                linkedin_source=leader.linkedin_source or "",
                source=leader.source_url or "",
                confidence=leader.confidence,
            )
            graph.add_edge(
                person,
                company,
                relation="leads",
                role=leader.role,
                confidence=leader.confidence,
                source=leader.source_url or "",
            )
        for email in profile.contacts.role_emails[:3]:
            contact_node = _node_id("contact", email)
            graph.add_node(contact_node, type="contact", label=email, kind="email")
            graph.add_edge(company, contact_node, relation="contact")
    return graph


def graph_to_dict(graph: nx.MultiDiGraph) -> dict[str, Any]:
    """Version-independent node-link serialisation."""
    return {
        "directed": graph.is_directed(),
        "multigraph": graph.number_of_edges() != len(list(graph.edges())),
        "graph": dict(graph.graph),
        "nodes": [{"id": node, **data} for node, data in graph.nodes(data=True)],
        "links": [
            {"source": source, "target": target, **data}
            for source, target, data in graph.edges(data=True)
        ],
    }


def to_dot(graph: nx.MultiDiGraph) -> str:
    lines = [
        "digraph leadforge {",
        '  graph [rankdir=LR, fontname="Helvetica", bgcolor="white"];',
        '  node [shape=box, style="rounded,filled", fontname="Helvetica", fillcolor="#f9fafb"];',
        '  edge [color="#98a2b3", fontname="Helvetica", fontsize=10];',
    ]
    for node, data in graph.nodes(data=True):
        label = str(data.get("label", node)).replace('"', "'")
        color = NODE_COLORS.get(str(data.get("type", "")), "#98a2b3")
        lines.append(f'  "{node}" [label="{label}", color="{color}"];')
    for source, target, data in graph.edges(data=True):
        relation = str(data.get("relation", "")).replace('"', "'")
        lines.append(f'  "{source}" -> "{target}" [label="{relation}"];')
    lines.append("}")
    return "\n".join(lines) + "\n"


def write_graph(graph: nx.MultiDiGraph, out_dir: Path | str) -> list[Path]:
    """Write ``graph.json`` and ``graph.dot``; returns both paths."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "graph.json"
    json_path.write_text(
        json.dumps(graph_to_dict(graph), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    dot_path = out / "graph.dot"
    dot_path.write_text(to_dot(graph), encoding="utf-8")
    return [json_path, dot_path]
