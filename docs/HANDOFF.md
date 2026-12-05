# Bloo AI — handoff

Last updated: 2026-12-05 (main) · Python-only stack merged; GitHub reports Python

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
| Python port | ✅ | runtime on 27810: WP-02 14/14, WP-05 20/20; WP-03 22/22 on 27811 pre-outage |
| Rust removal | ✅ | 0 `.rs` files; `Cargo.toml`/`Cargo.lock`/`crates/` gone |
| GitHub language | ✅ | Python 59.4% (210,285 B), no Rust; primary language `Python` |
| P6 crawler | ✅ | 20-page acceptance in `py/tests/test_crawl.py`; robots denial returns 400 |
| P7 eval harness | ✅ retrieval · ⏳ generation | retrieval baseline: hit@5 1.0, MRR 1.0, refusal 0.80 (20 questions); generation suite waits on an LLM key |

**Python tests:** 68 passed · **ruff:** clean · **pyright:** 0 errors · **CI:** Python gate
(green on `60c3ab2`, run 47506534628).

GitHub now reports **Python 59.4%** (210,285 bytes) and **no Rust**; the repository's
primary language is Python.

Current corpus: 5 published documents, 26 chunks (the five `content/seed/*.md` files).

> **LLM path paused (2026-12-05).** The Go subscription is parked (`403`), the Console
> balance is empty (`402`), and OpenCode free models are client-only: a direct API call
> returns `429 FreeUsageLimitError`. `/api/chat` therefore returns 502 until a paid key is
> configured. Retrieval and the whole eval retrieval suite are unaffected.

> **PRs:** #23 (Python runtime), #27 (eval harness + Rust removal + crawler),
> #28 (final handoff), #29 (Linguist rule), and #30 (Python docstring) are merged.
> #22/#24/#25/#26 were closed as superseded. No PRs are open.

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

| Metric | Value |
|---|---|
| search (embed + hybrid RRF) | 11 ms avg / 12 ms p95, Python on 27810 |
| answer p95 (WP-03 smoke, Python) | 5.33 s |
| THX-01 route (CPU) | 96 ms |
| THX-01 choice+number+cite+excerpt | 4.99 s |
| chunk size | avg 265 / max 448 tokens (cap 600) |
| RAM | ~509 MB with API + worker (each holds an ONNX session) |
| eval retrieval suite | 324 ms for 20 questions, after the embedding model loads |
| eval baseline | hit@5 1.0 · recall@10 1.0 · MRR 1.0 · refusal accuracy 0.80 (5 docs / 26 chunks) |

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

Each resets the database and leaves a mutated corpus. Afterwards restore the demo state:

```powershell
# start API + worker, then
curl -X POST localhost:27810/api/admin/sync
# publish everything that is ready
docker exec blooai-db psql -U bloo -d blooai -c "update documents set status='published' where status='ready';"
```

If startup fails with a migration checksum error: `scripts\reset-db.ps1` (type `RESET`),
then sync again.

---

## Next session

1. **Generation eval** — once an LLM key works, run
   `uv run python -m bloo.eval --suite generation` and record faithfulness, answer
   relevance and citation precision. Re-run `scripts\smoke-wp03.ps1` for the 22/22
   confirmation that the outage interrupted.
2. **WP-08 — hardening + demo**: offline demo mode (cached answers when the LLM fails),
   RAM/latency/index benchmarks, diagrams and the 90-second demo. This is the clean
   workaround for the paused subscription.
3. **Frontend/UX pass** — the owner is taking this; keep the contract: SSE event names
   `token` / `citations` / `done`, citation shape `{title, section_path, page_label, quote, url}`,
   and no PDF links.

---

## Repo map

```
py/bloo/core        config, db, migrations (runtime)
py/bloo/parse       pdfium/docx/html/md -> blocks (runtime)
py/bloo/ingest      chunk, queue, storage, pipeline, sync, crawl (runtime)
py/bloo/rag         embed, store (hybrid), thx, prompt, llm, retrieve (runtime)
py/bloo/eval        golden set, metrics, retrieval/generation suites, snapshots (runtime)
py/bloo/api         FastAPI app + routes (runtime)
py/bloo/worker.py   ingest loop (runtime)
content/seed        demo corpus (markdown)
eval/               golden.yaml, baseline.json, snapshots/
scripts/            dev, start, upgrade, sync, smoke tests, pdfium, reset-db
migrations/         LF only
templates/          base, chat, admin, thx01
static/             app.css, admin.js
```
