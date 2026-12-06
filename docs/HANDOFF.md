# Bloo AI — handoff

Last updated: 2026-12-06 (main) · WP-07 + WP-08 merged; Python-only stack

Read this first, then `PLAYBOOK.md` for the work packages. This file is the short version:
what exists, how to run it, what bit us, what is next.

---

## Where we are

| WP | State | Evidence |
|---|---|---|
| P0 scaffold | ✅ | compose, schema, CI, branch protection |
| P1 parsing | ✅ | 18 tests + real PDF via PDFium |
| P2 ingestion + queue | ✅ | smoke 14/14 |
| P3 retrieval + chat API | ✅ | smoke 22/22 |
| P4 chat UI | ✅ | streaming, citations, feedback, a11y pass |
| P5 admin console | ✅ | smoke 20/20 |
| Python port | ✅ | runtime on 27810: WP-02 14/14, WP-03 22/22, WP-05 20/20 |
| Rust removal | ✅ | 0 `.rs` files; `Cargo.toml`/`Cargo.lock`/`crates/` gone |
| GitHub language | ✅ | primary language `Python`, no Rust (Linguist refreshes asynchronously) |
| P6 crawler | ✅ | 20-page acceptance in `py/tests/test_crawl.py`; robots denial returns 400 |
| P7 eval harness | ✅ | 150 questions: retrieval hit@5 1.00, MRR 0.95, 1.8 s; generation refusal 0.993, faithfulness 0.86, relevance 0.81, citation 1.00 |
| P8 hardening + demo | ✅ | offline mode, measured benchmarks, diagrams, 8 screenshots, fresh clone 86 s |

**Python tests:** 80 passed · **ruff:** clean · **pyright:** 0 errors · **CI:** `gate`
and `retrieval gate` (green on `30bf618`).

GitHub reports **Python** as the primary language and **no Rust**. The language job is
asynchronous; check the `languages` API if the bar looks stale after a large merge.

Current corpus: 18 published documents, 106 chunks, all in `content/seed/`
(`README.md` and `manifest.json` are excluded).

> **Chat model.** Any OpenAI-compatible endpoint works. The demo uses NVIDIA NIM
> (`LLM_BASE_URL=https://integrate.api.nvidia.com/v1`,
> `LLM_MODEL=minimaxai/minimax-m3.1-flash`, `LLM_DISABLE_THINKING=1`). The free tier is
> 40 rpm, so one answer can occasionally wait out a `Retry-After`; the client retries
> 429/503 and empty answers. `scripts\check-llm.ps1` verifies the trio.

> **PRs:** #31 (handoff language state), #32 (owner-authorized merge rule) and #34
> (WP-07 + WP-08) are merged; #33 (NIM client) is contained in #34 and closed as
> superseded. No PRs are open.

---

## Running it

```powershell
cd D:\BLOO
START-BLOO.cmd            # db + API + worker (uv sync if needed)
```

| URL | |
|---|---|
| `http://127.0.0.1:27810` | student chat |
| `http://127.0.0.1:27810/admin` | knowledge console |
| `http://127.0.0.1:27810/thx01` | THX-01 model console |
| `http://127.0.0.1:27810/health` | health |

Ingestion runs in a second process (start.ps1 launches it for you):

```powershell
uv run python -m bloo.worker
```

THX-01 (routing) is a third process, optional:

```powershell
scripts\start-thx01.ps1    # 127.0.0.1:8095
```

Without it, routing degrades and answers still work.

### Crawl a site

The admin console has a **Crawl sources** panel (add a source, then Crawl). The API
is the same control surface:

```powershell
$config = @{
  start = @('https://campus.example.edu/admissions/')
  allow = @('/admissions/.*'); deny = @('/login')
  max_depth = 2; max_pages = 200; selector = 'main'
}
$body = @{ name = 'Admissions'; config = $config } | ConvertTo-Json -Depth 4
$source = Invoke-RestMethod -Uri http://127.0.0.1:27810/api/admin/sources `
  -Method Post -ContentType application/json -Body $body
Invoke-RestMethod -Uri "http://127.0.0.1:27810/api/admin/sources/$($source.source.id)/crawl" -Method Post
```

The report is `{new, changed, unchanged, removed}`; only new/changed pages are
queued for ingestion. A robots.txt denial or a page cap returns a 400 with the
reason instead of crashing.

---

## Measured numbers (for the report)

Full p50/p95/min/max, methodology and raw JSON: **`docs/BENCHMARKS.md`**.

| Metric | Value |
|---|---|
| embed p95 | 11.7 ms |
| retrieve p95 (dense + lexical + RRF, no separate rerank) | 8.1 ms |
| prepare p95 (concurrent route + retrieve) | 609.5 ms |
| route p50 / p95 (THX-01) | 546.3 / 614.4 ms |
| first token p50 / p95 (SSE, NIM) | 1.72 / 30.42 s |
| total p50 / p95 (SSE, NIM) | 2.17 / 33.69 s |
| RAM idle / during ingest | 592.9 / 593.0 MB (Postgres 47.7, app 545.2) |
| index size | chunks 0.77 MB, documents 0.19 MB, database 9.04 MB |
| re-ingest | 8.2 s for 18 documents / 106 chunks |
| eval retrieval | 1.8 s for 150 questions |
| eval generation | 801 s for 150 questions (LLM-bound) |
| chunk size | avg 265 / max 448 tokens (cap 600) |

---

## Decisions worth remembering

- **Python runtime.** FastAPI + Jinja2 + vanilla JS, `uv` + Python 3.12+.
  Python is the only runtime in the repository; Rust was removed in December 2026.
- **One Postgres.** pgvector + `tsvector` + RRF. No Redis, no Qdrant, no object store.
- **THX-01 is an accelerator, not a dependency.** Self-hosted (`doofz/THX-01`, Apache-2.0),
  used for routing at query time; citation spans use a local sentence picker
  (`BLOO_THX_CITATIONS=1` turns the model-backed extractor back on, +2–3 s).
- **Embeddings stay local:** `bge-small-en-v1.5`, 384 d, ONNX, ~130 MB. A remote
  OpenAI-compatible backend exists but is dormant (`BLOO_EMBED_PROVIDER=openai`).
- **Ports are frozen:** Postgres `27432`, app `27810`, THX sidecar `27812`. Compose project
  `blooai`. Never touch `D:\Trivya-Data-Pipeline`.
- **Nothing is answerable until `published`.** Retrieval reads `searchable_chunks` only.
- **The chat model is an OpenAI-compatible endpoint.** NIM + MiniMax needs
  `LLM_DISABLE_THINKING=1` (sent as `chat_template_kwargs.thinking=false`), otherwise the
  model spends the token budget on hidden reasoning and returns an empty answer.
- **Offline demo is explicit, never silent.** `app_settings.offline_demo` serves ten
  hand-checked answers with `meta.offline=true`, `model="offline-cache"` and an amber
  badge; uncached questions still return HTTP 502.
- **The eval gate is real.** `bloo.eval --suite retrieval --check` exits 1 when hit@5
  drops by more than 0.05. CI seeds and publishes the 18-document corpus first.
- **Benchmarks are measured, never estimated.** `scripts\bench.ps1` writes
  `docs/BENCHMARKS.md`; RRF lives inside the retrieval SQL, so there is no separate
  rerank row.
- **Crawl identity is `(source_id, canonical_url)`.** `documents.file_hash` is the
  sha256 of the normalised text, so navigation/script changes do not bump a version.
  Migration 0005 relaxes the live hash guard for crawl rows; uploads and `content/`
  files keep the old one-row-per-hash rule.

---

## Things that bit us (don't repeat)

1. **PowerShell 5.1 + native stderr.** `$ErrorActionPreference = 'Stop'` plus `2>&1` turns
   `uv`/psql progress lines into terminating errors. Never redirect native output; check
   `$LASTEXITCODE`.
2. **Migrations must stay LF.** `.gitattributes` pins `*.sql text eol=lf`. CRLF checkouts change
   the sha384 checksum and block startup.
3. **PDFium binds once per process.** Cache the `Pdfium` instance; rebinding fails with
   `PdfiumLibraryBindingsAlreadyInitialized`.
4. **OpenCode Go vs Console use different base paths.** Go key on the Console path returns
   `402`, which looks like "no credits". `scripts\check-llm.ps1` diagnoses it.
5. **Hash uniqueness must exclude archived rows.** Otherwise a changed or re-added file fails
   with a duplicate key (fixed in migration 0004).
6. **Deleting a stacked PR's base branch closes the child PR.** GitHub does not retarget
   automatically on delete. Retarget or merge bottom-up first, or consolidate the stack
   onto a fresh branch from `main` as #27 did.
7. **GitHub's language job can be dropped after a big squash merge.** The `languages`
   API kept the pre-merge Rust bytes (`Last-Modified` frozen at 2026-11-03) through
   normal pushes. It only refreshed after a default-branch toggle with a push on the
   new default branch, then restoring `main`. Check `Last-Modified` before trusting
   the language bar.
8. **PowerShell `>` writes UTF-16.** `git show ... > eval/baseline.json` wrote UTF-16LE
   with a BOM; the eval reads UTF-8, so the CI gate crashed before printing the check.
   Use `Set-Content -Encoding utf8` or write the file through Python.
9. **A free-tier `Retry-After` tail is not a regression.** One 429 with a 15 s
   `Retry-After` pushes an answer past 12 s. The WP-03 p95 budget is 20 s for six
   samples so provider noise does not fail the oracle.

---

## Smoke tests

```powershell
scripts\smoke-wp02.ps1    # ingestion: 14 checks
scripts\smoke-wp03.ps1    # retrieval/answers: 22 checks
scripts\smoke-wp05.ps1    # admin console: 20 checks

# Against a running Python API (no Rust binaries):
scripts\smoke-wp05.ps1 -BaseUrl http://127.0.0.1:27810
scripts\smoke-wp03.ps1 -BaseUrl http://127.0.0.1:27810 -UseRunning
scripts\smoke-wp02.ps1 -BaseUrl http://127.0.0.1:27810 -UseRunning
```

Each resets the database and leaves a mutated corpus. Afterwards restore the demo state
with the same one-command seed that `upgrade.ps1` uses:

```powershell
scripts\seed.ps1
```

It syncs `content/`, waits for the worker, publishes only `source_path like 'seed/*'`
and prints the final 18 documents / 106 chunks.

If startup fails with a migration checksum error: `scripts\reset-db.ps1` (type `RESET`),
then sync again.

---

## Next session

1. **Rehearse the demo** — follow `docs/DEMO.md`; the preflight warms the model, verifies
   THX-01 and turns offline mode off. Pull the network cable to prove the cached-answer
   path.
2. **Own the gaps** — `docs/LIMITATIONS.md` lists what is deliberately out of scope:
   single admin, English-only, no OCR, no ACL, pypdfium2 table fidelity, free-tier
   latency tail. Do not hide them in the report.
3. **Frontend/UX pass** — the owner is taking this; keep the contract: SSE event names
   `token` / `citations` / `done`, citation shape `{title, section_path, page_label, quote, url}`,
   and no PDF links.

---

## Repo map

```
py/bloo/core        config, db, migrations (runtime)
py/bloo/parse       pdfium/docx/html/md -> blocks (runtime)
py/bloo/ingest      chunk, queue, storage, pipeline, sync, crawl (runtime)
py/bloo/rag         embed, store (hybrid), thx, prompt, llm, retrieve, offline (runtime)
py/bloo/eval        golden set, metrics, retrieval/generation/bench suites, snapshots (runtime)
py/bloo/api         FastAPI app + routes (runtime)
py/bloo/worker.py   ingest loop (runtime)
content/seed        18 demo documents (markdown; README/manifest excluded)
docs/               BENCHMARKS, DEMO, LIMITATIONS, diagrams, screenshots, HANDOFF
eval/               golden.yaml (150), baseline.json, snapshots/
scripts/            dev, start, upgrade, seed, bench, smoke tests, pdfium, reset-db
migrations/         LF only
templates/          base, chat, admin, thx01
static/             app.css, admin.js
```
