# LeadForge

**An autonomous lead-enrichment agent.** Give it a company domain and it crawls the
site, cleans the pages, mines deterministic signals, asks an LLM for a structured
profile, verifies every claim against the source text, and writes JSON, CSV,
Markdown, HTML and graph reports.

Built for the Brio AI internship assignment with `postman.com`, `supabase.com` and
`vapi.ai` as the reference targets.

- **Multi-vendor LLM chain:** **Groq → OpenRouter → heuristic** automatic fallback
  (both OpenAI-compatible).
- **Zero-key fallback:** with no key it still produces a complete, verified report
  using a deterministic heuristic extractor + optional zero-key Wikidata lookup.
- **Zero-network mode:** `--offline` replays bundled fixtures for a fully
  reproducible demo (used by the tests and CI).
- **Evidence-first:** every quote is matched back to the crawled text; emails and
  phone numbers are only accepted when the regex-scanned signals confirm them.
- **Interactive web dashboard:** `python -m leadforge serve` launches a FastAPI
  backend with live SSE execution streaming, an interactive Canvas knowledge graph,
  confidence/evidence auditors, token-savings charts, and one-click exports.

---

## Quickstart

```bash
python -m venv .venv && . .venv/Scripts/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pip install --no-deps -e .
python -m playwright install chromium                 # only needed for the JS browser fetcher
```

Add **one** key to `.env` (copy `.env.example`) — nothing else is required:

```dotenv
GROQ_API_KEY=gsk_...            # https://console.groq.com/keys
# or
OPENROUTER_API_KEY=sk-or-...    # https://openrouter.ai/keys
```

```bash
# check keys, provider reachability, browser and fixtures (read-only)
python -m leadforge doctor

# live run against the three assignment targets (with Wikidata/search gap-fill)
python -m leadforge run postman.com supabase.com vapi.ai --graph

# launch the interactive FastAPI dashboard + live SSE streaming UI
python -m leadforge serve --open

# no keys, no network, no browser: replays fixtures/*.json and writes every artifact
python -m leadforge run postman.com supabase.com vapi.ai --offline --no-browser --graph

# re-print a saved run
python -m leadforge report output/output.json
```

`doctor` is the 5-second pre-flight: it masks each key, pings the vendor's
`/models` endpoint to prove the key is accepted, confirms the resolved
provider/model and the context budget, and checks that Chromium, the fixtures
and the output/cache directories are usable. Missing keys are a warning (the
agent still runs in heuristic mode); a rejected key or an unwritable directory
exits `1`.

### Provider selection

| `LLM_PROVIDER` / `--provider` | Behaviour |
| --- | --- |
| `auto` (default) | Groq if `GROQ_API_KEY` is set, else OpenRouter if `OPENROUTER_API_KEY` is set, else `none` |
| `groq` | Groq only; needs `GROQ_API_KEY` |
| `openrouter` | OpenRouter only; needs `OPENROUTER_API_KEY` |
| `none` | deterministic heuristic extractor, no network calls, $0 |

Default models: `openai/gpt-oss-120b` on Groq and
`meta-llama/llama-3.3-70b-instruct` on OpenRouter. Override with `LLM_MODEL` or
`--model`; any model id the account can see works, including OpenRouter `:free`
variants (priced at $0 in the cost ledger). Groq retired the `llama-3.3`
family, so the client also verifies the model list is reachable and falls back
to the heuristic extractor when a provider answers `model_not_found` or rejects
JSON mode (`response_format`).

If the LLM call fails after retries, the run does not die: the agent logs a
warning, falls back to the heuristic extractor for that domain and records the
fallback in `warnings`.

---

## Latest benchmark (`postman.com`, `supabase.com`, `vapi.ai`)

Measured live with `groq/openai/gpt-oss-120b` (fallback `openrouter/meta-llama/llama-3.3-70b-instruct`), Wikidata gap-fill enabled:

| Domain | Company | Confidence | Emails | Phones | Leaders | Quotes Verified | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `postman.com` | Postman | **93%** | 2 | 2 | 3 | 5/5 | $0.0014 |
| `supabase.com` | Supabase | **87%** | 5 | 0 | 2 *(incl. Paul Copplestone via Wikidata)* | 7/8 | $0.0016 |
| `vapi.ai` | Vapi | **65%** | 0 | 1 (`+18444398274`) | 0 | 4/4 | $0.0014 |

**Totals:** 13/24 unique pages read · 8,044,524 chars scraped → 27,097 sent (**99.7% trimmed**) · 3 LLM calls · **$0.0045** · 56.9s · **16/17 evidence quotes verified**.

---

## Interactive Web Dashboard (`leadforge serve`)

Run `python -m leadforge serve` and open `http://127.0.0.1:8000` (zero build step, zero external CDN dependencies):

- **KPI summary strip** — avg confidence, token savings %, verified quotes ratio, leader count, tokens in/out, and USD cost.
- **Companies dossier** — overview, ICP, clean product chips, copyable contacts, auditable confidence breakdown bars, leadership cards with provenance badges, evidence auditor (`VERIFIED`/`UNVERIFIED`), crawl waterfall, execution trace, and raw JSON.
- **Knowledge Graph** — interactive HTML5 Canvas force-directed graph (drag, pan, zoom, filter by `company`/`person`/`industry`/`product`/`contact`, click to inspect).
- **Live Run drawer** — stream any domains step-by-step via Server-Sent Events (`POST /api/runs/stream`) and switch between saved run snapshots.
- **Exports** — one-click download for `output.json`, `output.csv`, `people.csv`, `report.md`, `dossier.html`, `graph.json`, and `graph.dot`.

---

## How it works

```
domain
  │
  ├─ 1. robots gate ─────────── fetch robots.txt once, honour Disallow/Crawl-delay
  ├─ 2. homepage fetch ──────── Playwright (JS sites) → HTTPX fallback → disk cache
  ├─ 3. discovery ───────────── rank links (about/team/contact/careers/pricing/blog…)
  │                              + sitemap.xml + URL probes for missing roles;
  │                              user workspaces (/collection/, /team-workspace/) skipped
  ├─ 4. clean ───────────────── trafilatura + BeautifulSoup, boilerplate stripped,
  │                              JSON-LD / meta kept, per-page char cap
  ├─ 5. signals ─────────────── regex emails/phones/LinkedIn, name/role lines,
  │                              industry & HQ hints  (no LLM involved)
  ├─ 6. context budget ──────── fit pages into BUDGET_CHARS, highest-value first
  ├─ 7. extract ─────────────── Groq/OpenRouter JSON completion, schema repair loop,
  │                              or the deterministic heuristic extractor
  ├─ 8. verify ──────────────── quote → haystack match, contact allow-list,
  │                              leader validation, weighted confidence score
  └─ 9. report ──────────────── JSON · CSV · Markdown · HTML · graph (JSON + DOT)
```

### Package layout

| Module | Responsibility |
| --- | --- |
| `leadforge/agent.py` | `Enricher` orchestrates one domain end-to-end, records a trace, metrics and warnings |
| `leadforge/fetching/` | `http.py`, `browser.py`, `cache.py`, `robots.py`, `sitemap.py`, `detect.py` (JS-wall detection) |
| `leadforge/discovery.py` | URL scoring, candidate ranking, sitemap parsing, gap-fill probes |
| `leadforge/extraction/` | `cleaner.py` (HTML → text), `text.py` (normalisation), `signals.py` (regex facts) |
| `leadforge/context.py` | char-budget packing so only the useful text reaches the LLM |
| `leadforge/llm/` | `client.py` (Groq + OpenRouter), `prompts.py`, `extractor.py` (LLM + repair), `heuristic.py` |
| `leadforge/verification.py` | evidence matching, contact/leader cleaning, confidence scoring |
| `leadforge/search.py` | optional Tavily/Serper LinkedIn lookup + zero-key Wikidata entity gap-fill (`P856`-verified) |
| `leadforge/web/` | FastAPI backend (`app.py`) + zero-build interactive dashboard (`static/`) |
| `leadforge/reporters/` | `json.py`, `csv.py`, `markdown.py`, `html.py`, `graph.py` |
| `leadforge/telemetry.py` | token/cost ledger with per-model pricing |
| `leadforge/doctor.py` | read-only environment self-check behind `doctor` |
| `leadforge/cli.py` | Typer CLI: `run`, `doctor`, `report`, `version` |

---

## Verification & confidence

The LLM is treated as a *proposer*, never as a source of truth.

1. **Evidence quotes** — each quote the model attaches to a field is normalised
   (case, whitespace, quotes/dashes) and searched inside the combined page text
   (`build_haystack`). Quotes shorter than 8 characters are rejected. Verified
   quotes are surfaced in the report; unverified ones stay in `evidence` with
   `verified: false` so a reviewer can see what the model claimed. Each quote's
   URL is reconciled with the pages we fetched: a doubled scheme
   (`httpshttps://…`) is repaired, and a verified quote attributed to an unknown
   URL is re-attributed to the page that really contains it.
2. **Contacts allow-list** — an email/phone survives only if the deterministic
   regex scan of the raw pages (`signals`) found it. The model cannot invent an
   address like `first.last@company.com`. Extras are dropped and a warning is
   recorded. Phone scanning ignores URLs and rejects implausible digit groupings
   (a `4-4-4` slice of an Ashby job UUID such as `9898-4960-9931` is not a phone
   number; a bare unformatted run is only trusted in `+` international form).
3. **Leadership validation** — a person is kept only when the evidence is really
   about them: the quote must exist in the text *and* mention the person or their
   role, or a role keyword must sit within 220 characters of the name. Three
   look-alikes are filtered out:
   - *investors* — roles that credit another company ("Vercel Founder", listed
     under *Backers* on `supabase.com/company`);
   - *testimonial credits* — a name printed right after a closing quote
     (`"…"` → `Jakob Steinn, Co-founder`) or followed by a
     `/customers/…`, `/case-studies/…` link (`Jason Mitura, VP of Software
     Development [Read the case study]`). A name under a markdown heading is a
     bio block and is kept;
   - *unsupported roles* — a name whose role word never appears near it.
   LinkedIn URLs are kept only when they came from the page; confidence is built
   from quote support, proximity and a LinkedIn hit.
4. **Confidence** — a weighted sum of field evidence, contacts, leadership,
   LinkedIn presence and verified-quote ratio:

   | Component | Weight |
   | --- | --- |
   | `overview` | 0.20 |
   | `target_audience` | 0.15 |
   | `leadership` | 0.15 |
   | `contacts` | 0.12 |
   | `evidence_verified` | 0.10 |
   | `industry` | 0.08 |
   | `hq_location` | 0.08 |
   | `business_model` | 0.07 |
   | `linkedin_company_url` | 0.05 |

   The breakdown is stored per company (`confidence_breakdown`) so the number is
   auditable rather than decorative. A page-coverage factor discounts profiles
   built from a single thin page.

---

## Context & cost discipline

- **Only cleaned text is billed.** `metrics.token_savings_pct` reports the share
  of scraped characters that never reached the LLM (navigation, scripts, cookie
  banners, footers, duplicate pages).
- **Hard budget.** `BUDGET_CHARS` (default 28 000) caps what is sent; pages are
  packed by role value (about/team/contact first) with a per-page cap
  (`PAGE_CHAR_LIMIT`, default 9 000).
- **Signals before LLM.** Emails, phones, LinkedIn URLs, HQ and industry hints
  are extracted with regexes and passed as a compact block, so the model does not
  need to scan raw HTML for them.
- **Ledger.** Every call records provider, model, tokens in/out, attempt count
  and USD cost (`telemetry.py`). Groq and OpenRouter prices are in
  `PRICING_PER_MTOK`; unknown models cost 0.0 but are still counted, and
  OpenRouter `:free` slugs are always $0. Per-run totals appear in the summary
  table and in every report.
- **One extraction call per domain.** Schema errors trigger one repair prompt,
  not a full re-crawl; transport errors are retried with jittered exponential
  backoff and respect `Retry-After`.
- **Oversized prompts shrink instead of failing.** Groq's free tier caps tokens
  per minute (8000 TPM), so a 28 000-char prompt comes back as HTTP 413/429. Two
  defences: Groq prompts are *pre-sized* to `GROQ_BUDGET_CHARS` (default
  12 000 chars ≈ 3k tokens, leaving room for the 2k-token answer), and if the
  vendor still rejects the request the agent retries once at a third of the
  budget (never below 4 000 chars) before falling back to the heuristic. The
  warning list records the rejection and the smaller budget used.
- **Blanks are backfilled, never overwritten.** Models often skip soft fields
  (`industry`, `business_model`, `employee_range`, `hq_location`,
  `target_audience`). After a successful LLM extraction the deterministic
  extractor runs over the same pages and only fills *empty* fields — every value
  it can contribute is grounded in page text, JSON-LD or keyword counts. If the
  model listed fewer than three verified leaders, verified heuristic candidates
  top the list up (same grounding rules, so investors and testimonials are still
  dropped). Both are recorded in `warnings` and the `extract` trace step.

## Determinism & offline mode

- `--offline` loads `fixtures/<domain>.json` instead of touching the network and
  ignores LLM keys entirely: the run is the same on any machine, with or without
  internet, in CI.
- The heuristic extractor is a pure function of the pages and signals — no
  randomness, no API calls (ideal for diffing and for tests).
- Live runs stay close to deterministic: temperature 0.1, fixed prompt, fixed
  page ordering and stable sorting of every list in the output.

---

## Outputs

`python -m leadforge run <domains...>` writes everything into `--out-dir`
(default `output/`):

| File | Contents |
| --- | --- |
| `output.json` | canonical `RunReport`: profiles, evidence, confidence breakdowns, sources, metrics, trace, warnings |
| `output.csv` | one row per company (flat lead sheet) |
| `people.csv` | one row per leader with role, LinkedIn URL, source URL and quote |
| `report.md` | human-readable digest with tables and per-company sections |
| `dossier.html` | self-contained, printable dossier (no external assets) |
| `graph.json` / `graph.dot` | company–person–contact graph (`--graph`, on by default) |
| `logs/run.jsonl` | structured log, one JSON object per line (`--log-json` mirrors it to stdout) |

Every profile also carries `trace` (each pipeline step, its detail, duration and
ok flag), `sources` (URL, role, HTTP status, how it was fetched: `http`,
`browser`, `cache`, `fixture`) and `warnings`.

## CLI reference

```text
python -m leadforge run DOMAIN... [--graph/--no-graph] [--offline]
                                  [--browser/--no-browser] [--search/--no-search]
                                  [--provider NAME] [--model NAME] [--out-dir DIR]
                                  [--quiet|-q] [--verbose|-v]
                                  [--log-json] [--log-file PATH]
python -m leadforge serve [--host 127.0.0.1] [--port 8000] [--open/--no-open]
python -m leadforge doctor [--network/--no-network] [--provider NAME] [--model NAME]
python -m leadforge report output/output.json
python -m leadforge version
```

Exit codes: `0` every target enriched, `1` at least one target failed (a report
is still written), `2` usage error (e.g. `--provider openai`). `doctor` exits `1`
only when a configured key is rejected or a required directory is unwritable.

### Configuration (`.env`)

| Variable | Default | Purpose |
| --- | --- | --- |
| `LLM_PROVIDER` | `auto` | `auto`, `groq`, `openrouter` or `none` |
| `LLM_MODEL` | provider default | any Groq model id or OpenRouter slug |
| `LLM_TEMPERATURE` / `LLM_MAX_TOKENS` / `LLM_TIMEOUT_S` / `LLM_MAX_RETRIES` | `0.1` / `2000` / `90` / `2` | LLM request settings |
| `GROQ_API_KEY` | — | Groq key |
| `OPENROUTER_API_KEY` | — | OpenRouter key |
| `TAVILY_API_KEY` / `SERPER_API_KEY` | — | optional founder LinkedIn search APIs (`search.py`) |
| `ENABLE_SEARCH` / `SEARCH_TIMEOUT_S` | `true` / `12` | toggles Tavily/Serper + zero-key Wikidata gap-fill |
| `MAX_PAGES` / `CONCURRENCY` / `REQUEST_TIMEOUT_S` | `6` / `4` / `25` | crawler limits |
| `BROWSER_ENABLED` / `RESPECT_ROBOTS` | `true` / `true` | fetcher switches |
| `BUDGET_CHARS` / `PAGE_CHAR_LIMIT` | `28000` / `9000` | context budget |
| `GROQ_BUDGET_CHARS` | `12000` | Groq-only context cap that fits the free-tier TPM |
| `OUTPUT_DIR` / `CACHE_ENABLED` / `CACHE_DIR` | `output` / `true` / `.cache/pages` | output & cache |
| `LOG_LEVEL` | `INFO` | log verbosity |

## Tests & CI

```bash
pytest            # 120 tests, all offline: no network, no browser, no API keys
ruff check src tests
python -m leadforge doctor --no-network
python -m leadforge run postman.com supabase.com vapi.ai --offline --no-browser --no-graph --quiet --out-dir output-ci
```

The suite covers discovery, text cleaning, signal extraction, prompts/JSON
parsing, evidence verification, the heuristic extractor, provider selection
and wire format (Groq/OpenRouter), the offline end-to-end run, every reporter,
the `doctor` checks and the CLI (including `--provider` validation and exit
codes). CI runs the same steps on Python 3.11 and 3.12 and uploads `output-ci/`
as an artifact.

## Known limitations

- LinkedIn *personal* URLs are only returned when they appear on crawled pages
  or when `TAVILY_API_KEY` / `SERPER_API_KEY` is configured; nothing is guessed
  from a name. Wikidata gap-fill only accepts entities whose official website
  claim (`P856`) matches the target domain and labels them with provenance.
- Sites behind a hard login/paywall yield thin text; the profile degrades to low
  confidence with warnings instead of inventing facts.
- Testimonial filtering is heuristic: a name is dropped when a closing quote sits
  within 300 characters before it or a `/customers/…` link follows it. A site
  that prints customer quotes in an unusual layout can still slip through, so
  every leader carries its evidence quote and source URL for a reviewer to
  check (`vapi.ai` currently yields no leaders — its only named person on the
  site is an Amazon Ring customer, which is the correct outcome).
- `leadforge doctor` proves a key is accepted and the model is listed; it does
  not spend a completion, so the first real run can still hit a per-minute
  quota on the free tier (the agent then retries smaller or falls back).
- The browser fetcher needs `playwright install chromium`; without it the agent
  falls back to HTTPX and records the fallback in the source entry.
- OpenRouter pricing is an upstream average and can differ per routed provider;
  the ledger favours never crashing over cent-exact invoices.
- Box-drawing symbols in the summary table can look garbled on legacy Windows
  consoles; output files are UTF-8 and unaffected.



