/* LeadForge Dashboard — zero-build interactive SPA */
(() => {
  const state = {
    report: null,
    graph: null,
    selectedDomain: null,
    activeSubtab: "overview",
    activeView: "companies",
    nodeFilters: { company: true, person: true, industry: true, product: true, contact: true },
    graphSim: null,
  };

  const NODE_COLORS = {
    company: "#4f46e5",
    person: "#0e9384",
    industry: "#d97706",
    product: "#64748b",
    contact: "#0284c7",
  };

  const ARTIFACTS = [
    { name: "output.json", desc: "Canonical RunReport with profiles, evidence, trace, and confidence breakdowns." },
    { name: "output.csv", desc: "Flat lead sheet — one row per company ready for CRM import or Sheets." },
    { name: "people.csv", desc: "Leadership roster with roles, LinkedIn URLs, provenance, and quotes." },
    { name: "report.md", desc: "Clean Markdown digest with summary tables and per-company sections." },
    { name: "dossier.html", desc: "Self-contained printable HTML dossier (zero external assets)." },
    { name: "graph.json", desc: "Node-link knowledge graph connecting companies, leaders, products, and emails." },
    { name: "graph.dot", desc: "Graphviz DOT export for diagrams, VS Code previews, or presentations." },
  ];

  const $ = (sel) => document.querySelector(sel);
  const esc = (v) =>
    String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), 2200);
  }

  function confClass(c) {
    if (c >= 0.78) return "badge-ok";
    if (c >= 0.55) return "badge-warn";
    return "badge-err";
  }

  function fmtPct(v) {
    return `${Math.round((Number(v) || 0) * 100)}%`;
  }

  function fmtMoney(v) {
    return `$${(Number(v) || 0).toFixed(4)}`;
  }

  function fmtNum(v) {
    return (Number(v) || 0).toLocaleString();
  }

  function copyBtn(value) {
    return `<button class="copy-btn" type="button" data-copy="${esc(value)}" title="Copy">⧉</button>`;
  }

  /* -------- Theme -------- */
  const savedTheme = localStorage.getItem("lf_theme") || "light";
  document.documentElement.setAttribute("data-theme", savedTheme);
  $("#themeIcon").textContent = savedTheme === "dark" ? "☀" : "☾";
  $("#themeBtn").addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("lf_theme", next);
    $("#themeIcon").textContent = next === "dark" ? "☀" : "☾";
    if (state.graphSim) state.graphSim.draw();
  });

  /* -------- Boot & Fetch -------- */
  async function loadHealth() {
    try {
      const res = await fetch("/api/health");
      const h = await res.json();
      const chain = (h.provider_chain || []).map((p) => p.provider).join(" → ");
      $("#providerBadge").textContent = chain ? `LLM: ${chain}` : "LLM: heuristic ($0)";
      $("#searchBadge").textContent = `Search: ${h.search_backend}`;
    } catch {
      $("#providerBadge").textContent = "API offline";
    }
  }

  async function loadRunsList() {
    try {
      const res = await fetch("/api/runs");
      const data = await res.json();
      const select = $("#runSelect");
      const current = select.value || "latest";
      select.innerHTML = (data.runs || [])
        .map((r) => {
          const label =
            r.run_id === "latest"
              ? `Latest · ${(r.targets || []).join(", ")}`
              : `${r.run_id.slice(0, 15)} · ${r.count} co · ${fmtPct(r.avg_confidence)}`;
          return `<option value="${esc(r.run_id)}">${esc(label)}</option>`;
        })
        .join("");
      if (data.runs?.some((r) => r.run_id === current)) select.value = current;
    } catch {
      /* ignore */
    }
  }

  async function loadRun(runId = "latest") {
    const url = runId === "latest" ? "/api/report" : `/api/runs/${encodeURIComponent(runId)}`;
    const res = await fetch(url);
    if (!res.ok) {
      $("#kpiGrid").innerHTML = `<div class="kpi-card" style="grid-column:1/-1"><div class="kpi-label">No run data yet</div><p class="muted" style="margin:6px 0 0">Click <strong>+ New Run</strong> to enrich target domains live.</p></div>`;
      return;
    }
    const payload = await res.json();
    applyPayload(payload.report, payload.graph);
  }

  function applyPayload(report, graph) {
    state.report = report;
    state.graph = graph;
    if (!state.selectedDomain || !report.profiles.some((p) => p.domain === state.selectedDomain)) {
      state.selectedDomain = report.profiles[0]?.domain || null;
    }
    renderKPIs();
    renderCompanyList();
    renderDossier();
    renderAnalytics();
    renderExports();
    const dt = new Date(report.generated_at);
    $("#runStamp").textContent = `${report.provider}/${report.model} · ${isNaN(dt) ? report.generated_at : dt.toLocaleString()}`;
    if (state.activeView === "graph") initGraph();
  }

  /* -------- KPIs -------- */
  function renderKPIs() {
    const r = state.report;
    const t = r.totals || {};
    const avgConf = r.profiles.length
      ? r.profiles.reduce((s, p) => s + (p.confidence || 0), 0) / r.profiles.length
      : 0;
    const verified = r.profiles.reduce((s, p) => s + p.evidence.filter((e) => e.verified).length, 0);
    const totalEv = r.profiles.reduce((s, p) => s + p.evidence.length, 0);
    const leaders = r.profiles.reduce((s, p) => s + p.leadership.length, 0);
    const cards = [
      { label: "Avg Confidence", val: fmtPct(avgConf), sub: `${r.profiles.length} target(s)` },
      { label: "Token Savings", val: `${(t.token_savings_pct || 0).toFixed(1)}%`, sub: `${fmtNum(t.chars_scraped)} → ${fmtNum(t.chars_sent)} chars` },
      { label: "Evidence Verified", val: totalEv ? `${verified}/${totalEv}` : "—", sub: totalEv ? `${Math.round((verified / totalEv) * 100)}% verbatim match` : "No quotes" },
      { label: "Leaders Found", val: String(leaders), sub: `${r.profiles.filter((p) => p.leadership.some((l) => l.linkedin_url)).length} co w/ personal LinkedIn` },
      { label: "LLM Tokens", val: fmtNum((t.tokens_in || 0) + (t.tokens_out || 0)), sub: `${fmtNum(t.tokens_in)} in · ${fmtNum(t.tokens_out)} out` },
      { label: "Total Run Cost", val: fmtMoney(t.cost_usd), sub: `${t.llm_calls || 0} call(s) · ${(t.duration_s || 0).toFixed(1)}s` },
    ];
    $("#kpiGrid").innerHTML = cards
      .map((c) => `<div class="kpi-card"><div class="kpi-label">${esc(c.label)}</div><div class="kpi-val">${esc(c.val)}</div><div class="kpi-sub">${esc(c.sub)}</div></div>`)
      .join("");
  }

  /* -------- Companies List -------- */
  function renderCompanyList() {
    const r = state.report;
    $("#companyList").innerHTML = r.profiles
      .map((p) => {
        const active = p.domain === state.selectedDomain ? "active" : "";
        const vCount = p.evidence.filter((e) => e.verified).length;
        return `
          <button type="button" class="company-card ${active}" data-domain="${esc(p.domain)}">
            <div class="cc-top">
              <span class="cc-name">${esc(p.company_name || p.domain)}</span>
              <span class="badge ${confClass(p.confidence)}">${fmtPct(p.confidence)}</span>
            </div>
            <div class="cc-domain">${esc(p.domain)}</div>
            <div class="cc-bar"><span style="width:${Math.round(p.confidence * 100)}%"></span></div>
            <div class="cc-stats">
              <span>${p.leadership.length} leader(s)</span>
              <span>${p.contacts.emails.length} email(s)</span>
              <span>${vCount}/${p.evidence.length} quotes</span>
              <span>${fmtMoney(p.metrics.cost_usd)}</span>
            </div>
          </button>`;
      })
      .join("");
  }

  /* -------- Dossier -------- */
  function renderDossier() {
    const pane = $("#dossierPane");
    const p = state.report?.profiles.find((x) => x.domain === state.selectedDomain);
    if (!p) {
      pane.innerHTML = `<div class="empty-state">No company selected.</div>`;
      return;
    }

    const tabs = [
      ["overview", "Overview & ICP"],
      ["leadership", `Leadership (${p.leadership.length})`],
      ["evidence", `Evidence (${p.evidence.length})`],
      ["crawl", `Crawl & Trace (${p.sources.length})`],
      ["json", "Raw JSON"],
    ];

    let body = "";
    if (state.activeSubtab === "overview") {
      const bk = Object.entries(p.confidence_breakdown || {}).sort((a, b) => b[1] - a[1]);
      const weights = {
        overview: 0.2, target_audience: 0.15, leadership: 0.15, contacts: 0.12,
        evidence_verified: 0.1, industry: 0.08, hq_location: 0.08, business_model: 0.07,
        linkedin_company_url: 0.05,
      };
      body = `
        <div class="overview-box">
          <div class="kpi-label">Company Overview</div>
          <p>${esc(p.overview || "Not extracted.")}</p>
        </div>
        <div class="overview-box">
          <div class="kpi-label">Target Audience / ICP</div>
          <p>${esc(p.target_audience || "Not extracted.")}</p>
        </div>
        <dl class="field-grid">
          <div class="field-card"><dt>Industry</dt><dd>${esc(p.industry || "—")}</dd></div>
          <div class="field-card"><dt>HQ Location</dt><dd>${esc(p.hq_location || "—")}</dd></div>
          <div class="field-card"><dt>Business Model</dt><dd>${esc(p.business_model || "—")}</dd></div>
          <div class="field-card"><dt>Employees</dt><dd>${esc(p.employee_range || "—")}</dd></div>
          <div class="field-card"><dt>Founded</dt><dd>${esc(p.founding_year || "—")}</dd></div>
          <div class="field-card"><dt>Company LinkedIn</dt><dd>${p.contacts.linkedin_company_url ? `<a href="${esc(p.contacts.linkedin_company_url)}" target="_blank" rel="noreferrer">Open profile ↗</a>` : "—"}</dd></div>
          <div class="field-card"><dt>Contact Page</dt><dd>${p.contacts.contact_page ? `<a href="${esc(p.contacts.contact_page)}" target="_blank" rel="noreferrer">${esc(p.contacts.contact_page.replace(/^https?:\/\//, ""))} ↗</a>` : "—"}</dd></div>
          <div class="field-card"><dt>Phone Numbers</dt><dd>${p.contacts.phone_numbers.length ? p.contacts.phone_numbers.map((ph) => `<span class="chip">${esc(ph)} ${copyBtn(ph)}</span>`).join(" ") : "—"}</dd></div>
        </dl>
        <div class="field-card" style="margin-bottom:12px">
          <dt>Public Emails (${p.contacts.emails.length})</dt>
          <dd class="chip-list">${p.contacts.emails.length ? p.contacts.emails.map((e) => `<span class="chip">${esc(e)} ${copyBtn(e)}</span>`).join("") : "<span class='muted'>None found on crawled pages</span>"}</dd>
        </div>
        <div class="field-card" style="margin-bottom:16px">
          <dt>Products &amp; Capabilities</dt>
          <dd class="chip-list">${p.products.length ? p.products.map((pr) => `<span class="chip">${esc(pr)}</span>`).join("") : "<span class='muted'>—</span>"}</dd>
        </div>
        ${p.enrichment_sources?.length ? `<div class="field-card" style="margin-bottom:16px"><dt>External Enrichment Sources</dt><dd class="chip-list">${p.enrichment_sources.map((s) => `<span class="badge badge-subtle">${esc(s)}</span>`).join("")}</dd></div>` : ""}
        <div class="section-title">Auditable Confidence Breakdown</div>
        ${bk.map(([k, v]) => {
          const maxW = weights[k] || 0.2;
          return `<div class="bar-row"><span>${esc(k.replace(/_/g, " "))}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, (v / maxW) * 100)}%"></div></div><span class="bar-num">${v.toFixed(3)} / ${maxW.toFixed(2)}</span></div>`;
        }).join("")}
        ${p.warnings?.length ? `<div class="section-title">Warnings &amp; Provenance Notes</div><ul class="warn-list">${p.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}
      `;
    } else if (state.activeSubtab === "leadership") {
      body = p.leadership.length
        ? `<div class="leader-grid">${p.leadership.map((l) => `
            <div class="leader-card">
              <div class="leader-top">
                <div>
                  <div class="leader-name">${esc(l.name)}</div>
                  <div class="leader-role">${esc(l.role || "Leadership")}</div>
                </div>
                <span class="badge ${confClass(l.confidence)}">${fmtPct(l.confidence)}</span>
              </div>
              ${l.evidence_quote ? `<div class="leader-quote">“${esc(l.evidence_quote)}”</div>` : ""}
              <div class="leader-foot">
                ${l.linkedin_url ? `<a href="${esc(l.linkedin_url)}" target="_blank" rel="noreferrer">LinkedIn ↗</a>` : `<span class="muted">No LinkedIn URL</span>`}
                ${l.linkedin_source ? `<span class="badge badge-subtle">${esc(l.linkedin_source)}</span>` : ""}
                ${l.source_url ? `<a href="${esc(l.source_url)}" target="_blank" rel="noreferrer">Source ↗</a>` : ""}
              </div>
            </div>`).join("")}</div>`
        : `<div class="empty-state">No verified leadership members found on the site or Wikidata. Configure <code>TAVILY_API_KEY</code> or <code>SERPER_API_KEY</code> to enable founder LinkedIn discovery.</div>`;
    } else if (state.activeSubtab === "evidence") {
      body = p.evidence.length
        ? p.evidence.map((e) => `
            <div class="evidence-item">
              <div>
                <div class="evidence-quote">“${esc(e.quote)}”</div>
                <div class="evidence-url">${e.url ? `<a href="${esc(e.url)}" target="_blank" rel="noreferrer">${esc(e.url)} ↗</a>` : "No attributed URL"}</div>
              </div>
              <span class="badge ${e.verified ? "badge-ok" : "badge-warn"}">${e.verified ? "VERIFIED" : "UNVERIFIED"}</span>
            </div>`).join("")
        : `<div class="empty-state">No evidence quotes recorded.</div>`;
    } else if (state.activeSubtab === "crawl") {
      body = `
        <div class="section-title" style="margin-top:0">Pages Crawled &amp; Cleaned</div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>URL</th><th>Role</th><th>Via</th><th>Status</th><th>Raw → Clean</th><th>Tokens</th></tr></thead>
            <tbody>
              ${p.sources.map((s) => `
                <tr>
                  <td class="mono" style="max-width:340px;word-break:break-all">${esc(s.url)}</td>
                  <td><span class="chip">${esc(s.role)}</span></td>
                  <td>${esc(s.via)}</td>
                  <td><span class="badge ${s.ok ? "badge-ok" : "badge-err"}">${s.status || (s.ok ? "OK" : "ERR")}</span></td>
                  <td class="mono">${fmtNum(s.chars_raw)} → ${fmtNum(s.chars_clean)}</td>
                  <td class="mono">${fmtNum(s.est_tokens)}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
        <div class="section-title">Agent Execution Trace</div>
        <div class="trace-list">
          ${p.trace.map((t) => `
            <div class="trace-step">
              <span class="trace-name">${t.ok ? "●" : "✕"} ${esc(t.step)}</span>
              <span class="muted">${esc(t.detail)}</span>
              <span class="trace-dur">${fmtNum(t.duration_ms)} ms</span>
            </div>`).join("")}
        </div>
      `;
    } else {
      const jsonStr = JSON.stringify(p, null, 2);
      body = `<div style="display:flex;justify-content:flex-end;margin-bottom:8px"><button class="btn btn-sm" type="button" data-copy="${esc(jsonStr)}">Copy JSON</button></div><pre class="json-view">${esc(jsonStr)}</pre>`;
    }

    pane.innerHTML = `
      <div class="dossier-head">
        <div>
          <h2 class="dossier-title">
            ${esc(p.company_name || p.domain)}
            <a href="${esc(p.website)}" target="_blank" rel="noreferrer" style="font-size:13px;font-weight:500">${esc(p.domain)} ↗</a>
          </h2>
          <div class="dossier-meta">
            <span>Mode: <code>${esc(p.metrics.extraction_mode)}</code></span>
            <span>${p.metrics.pages_ok}/${p.metrics.pages_attempted} pages</span>
            <span>${(p.metrics.token_savings_pct || 0).toFixed(1)}% HTML trimmed</span>
            <span>${fmtMoney(p.metrics.cost_usd)}</span>
            <span>${(p.metrics.duration_s || 0).toFixed(1)}s</span>
          </div>
        </div>
        <span class="score-pill badge ${confClass(p.confidence)}">${fmtPct(p.confidence)} confidence</span>
      </div>
      <div class="subtabs">${tabs.map(([id, label]) => `<button type="button" class="subtab ${state.activeSubtab === id ? "active" : ""}" data-subtab="${id}">${esc(label)}</button>`).join("")}</div>
      ${body}
    `;
  }

  /* -------- Analytics -------- */
  function renderAnalytics() {
    const profiles = state.report?.profiles || [];
    const maxScraped = Math.max(1, ...profiles.map((p) => p.metrics.chars_scraped || 0));
    const maxTok = Math.max(1, ...profiles.map((p) => (p.metrics.tokens_in || 0) + (p.metrics.tokens_out || 0)));
    const maxCost = Math.max(0.0001, ...profiles.map((p) => p.metrics.cost_usd || 0));
    const maxDur = Math.max(0.1, ...profiles.map((p) => p.metrics.duration_s || 0));

    $("#analyticsGrid").innerHTML = `
      <div class="card">
        <h3>Context Optimization (Raw HTML → LLM Prompt)</h3>
        <p class="sub">Stripping scripts, styles, SVGs, and boilerplate cuts token cost by ~99%.</p>
        ${profiles.map((p) => `
          <div style="margin-bottom:14px">
            <div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:4px">
              <strong>${esc(p.company_name || p.domain)}</strong>
              <span class="mono">${fmtNum(p.metrics.chars_scraped)} → ${fmtNum(p.metrics.chars_sent)} (${p.metrics.token_savings_pct}% saved)</span>
            </div>
            <div class="bar-track" style="height:10px;margin-bottom:4px"><div class="bar-fill" style="width:${(p.metrics.chars_scraped / maxScraped) * 100}%;background:var(--line-strong)"></div></div>
            <div class="bar-track" style="height:6px"><div class="bar-fill" style="width:${Math.max(1.5, (p.metrics.chars_sent / maxScraped) * 100)}%"></div></div>
          </div>`).join("")}
      </div>
      <div class="card">
        <h3>Token Usage per Domain</h3>
        <p class="sub">Prompt tokens vs completion tokens billed to the active LLM vendor.</p>
        ${profiles.map((p) => {
          const tot = (p.metrics.tokens_in || 0) + (p.metrics.tokens_out || 0);
          return `<div class="bar-row"><span>${esc(p.company_name || p.domain)}</span><div class="bar-track" style="height:10px"><div class="bar-fill" style="width:${(tot / maxTok) * 100}%"></div></div><span class="bar-num">${fmtNum(tot)}</span></div>`;
        }).join("")}
      </div>
      <div class="card">
        <h3>Estimated Cost (USD)</h3>
        <p class="sub">Tracked in LeadForge's CostLedger across retries and fallback vendors.</p>
        ${profiles.map((p) => `<div class="bar-row"><span>${esc(p.company_name || p.domain)}</span><div class="bar-track" style="height:10px"><div class="bar-fill" style="width:${Math.max(2, (p.metrics.cost_usd / maxCost) * 100)}%;background:#0e9384"></div></div><span class="bar-num">${fmtMoney(p.metrics.cost_usd)}</span></div>`).join("")}
      </div>
      <div class="card">
        <h3>End-to-End Latency</h3>
        <p class="sub">Total wall time per target including crawling, signals, LLM extraction, and verification.</p>
        ${profiles.map((p) => `<div class="bar-row"><span>${esc(p.company_name || p.domain)}</span><div class="bar-track" style="height:10px"><div class="bar-fill" style="width:${(p.metrics.duration_s / maxDur) * 100}%;background:#d97706"></div></div><span class="bar-num">${p.metrics.duration_s.toFixed(1)}s</span></div>`).join("")}
      </div>
    `;
  }

  /* -------- Exports -------- */
  function renderExports() {
    $("#exportsGrid").innerHTML = ARTIFACTS.map((a) => `
      <div class="export-card">
        <div>
          <div class="export-title">${esc(a.name)}</div>
          <div class="export-desc">${esc(a.desc)}</div>
        </div>
        <a class="btn btn-sm" href="/api/artifacts/${encodeURIComponent(a.name)}" download="${esc(a.name)}">Download ${esc(a.name)} ↓</a>
      </div>`).join("");
  }

  /* -------- Interactive Force-Directed Knowledge Graph -------- */
  function initGraph() {
    const graph = state.graph;
    if (!graph || !graph.nodes?.length) return;

    const types = Object.keys(NODE_COLORS);
    $("#graphFilters").innerHTML = types
      .map((t) => {
        const count = graph.nodes.filter((n) => n.type === t).length;
        const off = state.nodeFilters[t] ? "" : "off";
        return `<button type="button" class="filter-pill ${off}" data-ftype="${t}"><span class="dot" style="background:${NODE_COLORS[t]}"></span>${t} (${count})</button>`;
      })
      .join("");

    const canvas = $("#graphCanvas");
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const W = Math.max(400, rect.width);
    const H = Math.max(520, rect.height);
    canvas.width = W * dpr;
    canvas.height = H * dpr;
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);

    // Seed node positions in a tidy ring per type
    const nodes = graph.nodes.map((n, i) => {
      const ang = (i / graph.nodes.length) * Math.PI * 2;
      const r = n.type === "company" ? 110 : 210 + (i % 3) * 35;
      return { ...n, x: W / 2 + Math.cos(ang) * r, y: H / 2 + Math.sin(ang) * r, vx: 0, vy: 0, r: n.type === "company" ? 20 : n.type === "person" ? 13 : 9 };
    });
    const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
    const links = (graph.links || [])
      .filter((l) => byId[l.source] && byId[l.target])
      .map((l) => ({ ...l, s: byId[l.source], t: byId[l.target] }));

    let panX = 0, panY = 0, zoom = 1;
    let dragging = null, panning = false, lastX = 0, lastY = 0, selected = null, hovered = null;
    let animId = 0, ticks = 0;

    const visible = (n) => state.nodeFilters[n.type] !== false;
    const toWorld = (sx, sy) => [(sx - panX) / zoom, (sy - panY) / zoom];

    function step() {
      const repulsion = 2200;
      const springLen = 105;
      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        if (!visible(a)) continue;
        // Center gravity
        a.vx += (W / 2 - a.x) * 0.0016;
        a.vy += (H / 2 - a.y) * 0.0016;
        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j];
          if (!visible(b)) continue;
          let dx = a.x - b.x, dy = a.y - b.y;
          let d2 = dx * dx + dy * dy + 1;
          if (d2 > 220000) continue;
          let f = repulsion / d2;
          let d = Math.sqrt(d2);
          let fx = (dx / d) * f, fy = (dy / d) * f;
          a.vx += fx; a.vy += fy; b.vx -= fx; b.vy -= fy;
        }
      }
      for (const l of links) {
        if (!visible(l.s) || !visible(l.t)) continue;
        const dx = l.t.x - l.s.x, dy = l.t.y - l.s.y;
        const d = Math.sqrt(dx * dx + dy * dy) || 1;
        const k = (d - springLen) * 0.032;
        const fx = (dx / d) * k, fy = (dy / d) * k;
        l.s.vx += fx; l.s.vy += fy; l.t.vx -= fx; l.t.vy -= fy;
      }
      for (const n of nodes) {
        if (n === dragging) continue;
        n.vx *= 0.82; n.vy *= 0.82;
        n.x += n.vx; n.y += n.vy;
      }
    }

    function draw() {
      const dark = document.documentElement.getAttribute("data-theme") === "dark";
      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.translate(panX, panY);
      ctx.scale(zoom, zoom);

      ctx.strokeStyle = dark ? "rgba(148,163,184,0.28)" : "rgba(100,116,139,0.28)";
      ctx.lineWidth = 1.2 / zoom;
      for (const l of links) {
        if (!visible(l.s) || !visible(l.t)) continue;
        const active = selected && (l.s === selected || l.t === selected);
        ctx.beginPath();
        ctx.strokeStyle = active ? (dark ? "#818cf8" : "#4f46e5") : (dark ? "rgba(148,163,184,0.25)" : "rgba(100,116,139,0.25)");
        ctx.lineWidth = active ? 2.2 / zoom : 1.2 / zoom;
        ctx.moveTo(l.s.x, l.s.y);
        ctx.lineTo(l.t.x, l.t.y);
        ctx.stroke();
      }

      for (const n of nodes) {
        if (!visible(n)) continue;
        const color = NODE_COLORS[n.type] || "#64748b";
        ctx.beginPath();
        ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
        if (n === selected || n === hovered) {
          ctx.lineWidth = 3 / zoom;
          ctx.strokeStyle = dark ? "#f8fafc" : "#0f172a";
          ctx.stroke();
        }
        ctx.font = `${n.type === "company" ? 600 : 500} ${n.type === "company" ? 12.5 : 10.5}px ${getComputedStyle(document.body).fontFamily}`;
        ctx.textAlign = "center";
        ctx.fillStyle = dark ? "#e2e8f0" : "#1e293b";
        ctx.fillText(String(n.label).slice(0, 26), n.x, n.y + n.r + 13);
      }
      ctx.restore();
    }

    function loop() {
      if (ticks < 220 || dragging) {
        step();
        ticks++;
      }
      draw();
      animId = requestAnimationFrame(loop);
    }

    function hit(wx, wy) {
      for (let i = nodes.length - 1; i >= 0; i--) {
        const n = nodes[i];
        if (!visible(n)) continue;
        const dx = wx - n.x, dy = wy - n.y;
        if (dx * dx + dy * dy <= (n.r + 5) * (n.r + 5)) return n;
      }
      return null;
    }

    function inspect(n) {
      selected = n;
      const el = $("#nodeInspector");
      if (!n) {
        el.innerHTML = `<h3>Node Inspector</h3><p class="muted">Click any node in the graph to inspect its attributes.</p>`;
        return;
      }
      const attrs = Object.entries(n).filter(([k, v]) => !["x", "y", "vx", "vy", "r", "id"].includes(k) && v !== "" && v !== null && v !== undefined);
      el.innerHTML = `
        <span class="badge badge-subtle" style="margin-bottom:8px"><span class="dot" style="background:${NODE_COLORS[n.type]}"></span>${esc(n.type)}</span>
        <h3>${esc(n.label)}</h3>
        <div class="insp-kv">
          ${attrs.map(([k, v]) => {
            const val = String(v).startsWith("http")
              ? `<a href="${esc(v)}" target="_blank" rel="noreferrer">${esc(v)} ↗</a>`
              : esc(v);
            return `<div><div class="insp-k">${esc(k.replace(/_/g, " "))}</div><div>${val}</div></div>`;
          }).join("")}
        </div>
        ${n.type === "company" ? `<button class="btn btn-sm btn-primary" style="margin-top:14px;width:100%" type="button" data-open-domain="${esc(n.domain)}">Open Company Dossier</button>` : ""}
      `;
    }

    canvas.onmousedown = (e) => {
      const r = canvas.getBoundingClientRect();
      const [wx, wy] = toWorld(e.clientX - r.left, e.clientY - r.top);
      const n = hit(wx, wy);
      lastX = e.clientX; lastY = e.clientY;
      if (n) { dragging = n; inspect(n); }
      else { panning = true; }
      draw();
    };
    window.onmousemove = (e) => {
      const r = canvas.getBoundingClientRect();
      if (dragging) {
        const [wx, wy] = toWorld(e.clientX - r.left, e.clientY - r.top);
        dragging.x = wx; dragging.y = wy; dragging.vx = 0; dragging.vy = 0;
        draw();
      } else if (panning) {
        panX += e.clientX - lastX; panY += e.clientY - lastY;
        lastX = e.clientX; lastY = e.clientY;
        draw();
      } else if (state.activeView === "graph") {
        const [wx, wy] = toWorld(e.clientX - r.left, e.clientY - r.top);
        hovered = hit(wx, wy);
        canvas.style.cursor = hovered ? "pointer" : "grab";
      }
    };
    window.onmouseup = () => { dragging = null; panning = false; };
    canvas.onwheel = (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.12 : 0.89;
      zoom = Math.max(0.4, Math.min(2.8, zoom * factor));
      draw();
    };

    if (state.graphSim?.stop) state.graphSim.stop();
    loop();
    state.graphSim = {
      draw,
      reset: () => { panX = 0; panY = 0; zoom = 1; ticks = 0; draw(); },
      fit: () => { panX = 0; panY = 0; zoom = 1; draw(); },
      stop: () => cancelAnimationFrame(animId),
    };
  }

  /* -------- Live SSE Run Drawer -------- */
  const openDrawer = () => { $("#drawerBackdrop").classList.remove("hidden"); $("#runDrawer").classList.remove("hidden"); };
  const closeDrawer = () => { $("#drawerBackdrop").classList.add("hidden"); $("#runDrawer").classList.add("hidden"); };
  $("#newRunBtn").addEventListener("click", openDrawer);
  $("#closeDrawerBtn").addEventListener("click", closeDrawer);
  $("#drawerBackdrop").addEventListener("click", closeDrawer);

  document.querySelectorAll("[data-preset]").forEach((btn) => {
    btn.addEventListener("click", () => { $("#domainsInput").value = btn.dataset.preset.split(",").map((s) => s.trim()).join("\n"); });
  });

  function logStream(tag, text, cls = "") {
    const log = $("#streamLog");
    if (log.querySelector(".stream-empty")) log.innerHTML = "";
    const row = document.createElement("div");
    row.className = "log-line";
    row.innerHTML = `<span class="log-tag ${cls}">${esc(tag)}</span><span>${esc(text)}</span>`;
    log.appendChild(row);
    log.scrollTop = log.scrollHeight;
  }

  $("#runForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const domains = $("#domainsInput").value.split(/[\n,\s]+/).map((s) => s.trim()).filter(Boolean);
    if (!domains.length) return toast("Enter at least one domain");
    const btn = $("#startRunBtn");
    btn.disabled = true;
    $("#streamStatus").textContent = "Running…";
    $("#streamLog").innerHTML = "";

    try {
      const resp = await fetch("/api/runs/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          domains,
          provider: $("#providerInput").value,
          model: $("#modelInput").value.trim() || null,
          browser: $("#browserToggle").checked,
          search: $("#searchToggle").checked,
          offline: $("#offlineToggle").checked,
        }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: resp.statusText }));
        throw new Error(err.detail || "Stream request failed");
      }
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const parts = buf.split("\n\n");
        buf = parts.pop() || "";
        for (const chunk of parts) {
          let ev = "message", dataRaw = "";
          for (const line of chunk.split("\n")) {
            if (line.startsWith("event:")) ev = line.slice(6).trim();
            if (line.startsWith("data:")) dataRaw += line.slice(5).trim();
          }
          if (!dataRaw) continue;
          const data = JSON.parse(dataRaw);
          if (ev === "run_start") {
            const mode = data.offline ? "offline fixtures" : `${data.provider}/${data.model}`;
            logStream("START", `${data.domains.join(", ")} · ${mode} · search=${data.search}`);
          } else if (ev === "domain_start") {
            logStream("DOMAIN", `→ ${data.domain}`);
          } else if (ev === "step") {
            logStream(data.step.toUpperCase(), `${data.domain}: ${data.detail} (${data.duration_ms}ms)`, data.ok ? "log-ok" : "log-err");
          } else if (ev === "domain_done") {
            logStream("DONE", `${data.domain}: ${fmtPct(data.confidence)} · ${data.leaders} leader(s) · ${fmtMoney(data.cost_usd)}`, data.ok ? "log-ok" : "log-err");
          } else if (ev === "run_done") {
            $("#streamStatus").textContent = "Complete";
            logStream("SAVED", `Run ${data.run_id} written to output/`, "log-ok");
            applyPayload(data.report, data.graph);
            await loadRunsList();
            toast("Enrichment complete!");
          } else if (ev === "run_error") {
            $("#streamStatus").textContent = "Error";
            logStream("ERROR", data.error, "log-err");
          }
        }
      }
    } catch (err) {
      $("#streamStatus").textContent = "Failed";
      logStream("ERROR", err.message, "log-err");
    } finally {
      btn.disabled = false;
    }
  });

  /* -------- Global Click Delegation -------- */
  document.addEventListener("click", (e) => {
    const tab = e.target.closest(".tab");
    if (tab) {
      document.querySelectorAll(".tab").forEach((t) => { t.classList.remove("active"); t.setAttribute("aria-selected", "false"); });
      tab.classList.add("active"); tab.setAttribute("aria-selected", "true");
      state.activeView = tab.dataset.view;
      document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
      $(`#view-${state.activeView}`).classList.add("active");
      if (state.activeView === "graph") initGraph();
      return;
    }
    const cc = e.target.closest(".company-card");
    if (cc) { state.selectedDomain = cc.dataset.domain; renderCompanyList(); renderDossier(); return; }
    const st = e.target.closest(".subtab");
    if (st) { state.activeSubtab = st.dataset.subtab; renderDossier(); return; }
    const cp = e.target.closest("[data-copy]");
    if (cp) { navigator.clipboard.writeText(cp.dataset.copy).then(() => toast("Copied to clipboard")); return; }
    const fp = e.target.closest("[data-ftype]");
    if (fp) { state.nodeFilters[fp.dataset.ftype] = !state.nodeFilters[fp.dataset.ftype]; fp.classList.toggle("off"); state.graphSim?.draw(); return; }
    const od = e.target.closest("[data-open-domain]");
    if (od) {
      state.selectedDomain = od.dataset.openDomain;
      document.querySelector('.tab[data-view="companies"]').click();
      renderCompanyList(); renderDossier();
    }
  });

  $("#graphResetBtn").addEventListener("click", () => state.graphSim?.reset());
  $("#graphFitBtn").addEventListener("click", () => state.graphSim?.fit());
  $("#runSelect").addEventListener("change", (e) => loadRun(e.target.value));

  /* -------- Init -------- */
  (async () => {
    await Promise.all([loadHealth(), loadRunsList(), loadRun("latest")]);
  })();
})();
