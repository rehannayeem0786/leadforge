"""Self-contained HTML dossier (``dossier.html``) rendered with Jinja2."""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment

from leadforge.models import RunReport

_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LeadForge dossier</title>
<style>
  :root { --ink:#101828; --muted:#667085; --line:#e4e7ec; --accent:#4f46e5; --bg:#f9fafb; }
  * { box-sizing: border-box; }
  body { margin:0; padding:32px; background:var(--bg); color:var(--ink);
         font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }
  header, section { max-width: 1040px; margin: 0 auto 24px; }
  h1 { margin:0 0 4px; font-size:26px; }
  h2 { margin:0 0 4px; font-size:20px; }
  h3 { margin:20px 0 8px; font-size:14px; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); }
  .meta { color:var(--muted); font-size:13px; }
  .card { background:#fff; border:1px solid var(--line); border-radius:12px; padding:24px; margin-bottom:20px; }
  .pill { display:inline-block; padding:2px 10px; border-radius:999px; background:#eef2ff;
          color:var(--accent); font-size:12px; font-weight:600; margin-left:8px; vertical-align:middle; }
  .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:12px; margin-top:16px; }
  .field { border:1px solid var(--line); border-radius:8px; padding:10px 12px; }
  .field dt { color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:.05em; }
  .field dd { margin:4px 0 0; }
  table { width:100%; border-collapse:collapse; margin-top:8px; font-size:14px; }
  th, td { text-align:left; padding:7px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
  th { color:var(--muted); font-weight:600; font-size:12px; text-transform:uppercase; }
  code { background:#f2f4f7; padding:1px 5px; border-radius:4px; font-size:13px; }
  a { color:var(--accent); }
  .bar { height:6px; background:#eef2ff; border-radius:3px; overflow:hidden; width:120px; display:inline-block; vertical-align:middle; }
  .bar span { display:block; height:100%; background:var(--accent); }
  .warn { color:#b54708; font-size:13px; }
  .summary td:first-child { font-weight:600; }
</style>
</head>
<body>
<header>
  <h1>LeadForge dossier</h1>
  <div class="meta">Generated {{ generated_at }} · provider <code>{{ report.provider }}</code>
    · model <code>{{ report.model }}</code> · mode <code>{{ report.totals.extraction_mode }}</code></div>
</header>

<section class="card">
  <h2>Run summary</h2>
  <table class="summary">
    <tr><th>Domain</th><th>Company</th><th>Confidence</th><th>Emails</th><th>Leaders</th><th>Cost</th></tr>
    {% for p in report.profiles %}
    <tr>
      <td><a href="#{{ loop.index }}">{{ p.domain }}</a></td>
      <td>{{ p.company_name or "—" }}</td>
      <td><span class="bar"><span style="width: {{ (p.confidence * 100) | round(0) }}%"></span></span>
          {{ "%.0f"|format(p.confidence * 100) }}%</td>
      <td>{{ p.contacts.emails | length }}</td>
      <td>{{ p.leadership | length }}</td>
      <td>${{ "%.4f"|format(p.metrics.cost_usd) }}</td>
    </tr>
    {% endfor %}
  </table>
  <p class="meta">{{ report.totals.pages_ok }}/{{ report.totals.pages_attempted }} pages read ·
    {{ "{:,}".format(report.totals.chars_scraped) }} chars scraped →
    {{ "{:,}".format(report.totals.chars_sent) }} sent
    ({{ "%.1f"|format(report.totals.token_savings_pct) }}% saved) ·
    {{ report.totals.llm_calls }} LLM calls · ${{ "%.4f"|format(report.totals.cost_usd) }} ·
    {{ "%.1f"|format(report.totals.duration_s) }}s</p>
</section>

{% for p in report.profiles %}
<section class="card" id="{{ loop.index }}">
  <h2>{{ p.company_name or p.domain }}<span class="pill">{{ "%.0f"|format(p.confidence * 100) }}% confident</span></h2>
  <div class="meta"><a href="{{ p.website }}">{{ p.website }}</a> · <code>{{ p.metrics.extraction_mode }}</code>
    · {{ p.metrics.pages_ok }}/{{ p.metrics.pages_attempted }} pages · {{ "%.1f"|format(p.metrics.duration_s) }}s</div>

  <dl class="grid">
    <div class="field"><dt>Overview</dt><dd>{{ p.overview or "—" }}</dd></div>
    <div class="field"><dt>Target audience</dt><dd>{{ p.target_audience or "—" }}</dd></div>
    <div class="field"><dt>Industry</dt><dd>{{ p.industry or "—" }}</dd></div>
    <div class="field"><dt>HQ</dt><dd>{{ p.hq_location or "—" }}</dd></div>
    <div class="field"><dt>Business model</dt><dd>{{ p.business_model or "—" }}</dd></div>
    <div class="field"><dt>Employees</dt><dd>{{ p.employee_range or "—" }}</dd></div>
    <div class="field"><dt>Products</dt><dd>{{ p.products | join(", ") or "—" }}</dd></div>
    <div class="field"><dt>Emails</dt><dd>{{ p.contacts.emails | join(", ") or "—" }}</dd></div>
    <div class="field"><dt>Phones</dt><dd>{{ p.contacts.phone_numbers | join(", ") or "—" }}</dd></div>
    <div class="field"><dt>LinkedIn</dt><dd>{% if p.contacts.linkedin_company_url %}
      <a href="{{ p.contacts.linkedin_company_url }}">{{ p.contacts.linkedin_company_url }}</a>{% else %}—{% endif %}</dd></div>
  </dl>

  {% if p.leadership %}
  <h3>Leadership</h3>
  <table>
    <tr><th>Name</th><th>Role</th><th>LinkedIn</th><th>Confidence</th><th>Source</th></tr>
    {% for l in p.leadership %}
    <tr>
      <td>{{ l.name }}</td><td>{{ l.role or "—" }}</td>
      <td>{% if l.linkedin_url %}<a href="{{ l.linkedin_url }}">profile</a>{% else %}—{% endif %}</td>
      <td>{{ "%.0f"|format(l.confidence * 100) }}%</td>
      <td>{% if l.source_url %}<a href="{{ l.source_url }}">{{ l.source_url }}</a>{% else %}—{% endif %}</td>
    </tr>
    {% endfor %}
  </table>
  {% endif %}

  {% if p.evidence %}
  <h3>Evidence</h3>
  <table>
    <tr><th>Quote</th><th>Page</th><th>Verified</th></tr>
    {% for e in p.evidence %}
    <tr><td>{{ e.quote }}</td><td>{{ e.url or "—" }}</td><td>{{ "yes" if e.verified else "no" }}</td></tr>
    {% endfor %}
  </table>
  {% endif %}

  {% if p.warnings %}
  <h3>Warnings</h3>
  <ul class="warn">{% for w in p.warnings %}<li>{{ w }}</li>{% endfor %}</ul>
  {% endif %}
</section>
{% endfor %}
</body>
</html>
"""

_ENV = Environment(autoescape=True, trim_blocks=True, lstrip_blocks=True)


def render_html(report: RunReport) -> str:
    generated_at = report.generated_at.strftime("%Y-%m-%d %H:%M UTC")
    return _ENV.from_string(_TEMPLATE).render(report=report, generated_at=generated_at)


def write_html(report: RunReport, out_dir: Path | str) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "dossier.html"
    path.write_text(render_html(report), encoding="utf-8")
    return path
