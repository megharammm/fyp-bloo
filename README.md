# Bloo AI

Internal smart-campus assistant. Ask a question in plain English, get an answer drawn only
from published campus documents — with the exact sentence it came from.

Runtime is Python 3.12+ (FastAPI + asyncpg + fastembed) with server-rendered Jinja
templates. One Postgres. No Node, no vector service, no Rust — Python is the only
runtime in the repository.

```
question ──► route ──► retrieve (dense + lexical) ──► rerank ──► generate ──► verify
             THX-01        pgvector + tsvector         THX-01      LLM        THX-01
```

---

## Quickstart

**First time on a laptop** (uv, Docker Desktop, git, git-lfs):

```powershell
git clone https://github.com/megharammm/fyp-bloo.git D:\BLOO
cd D:\BLOO
git lfs install
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

It checks the toolchain, starts Docker, writes `.env`, asks for the two API keys, creates the
database, syncs the Python environment, and opens the browser.

**Every day after that:** double-click `START-BLOO.cmd`. Stop with `STOP-BLOO.cmd`.

| URL | |
|---|---|
| <http://127.0.0.1:27810> | chat |
| <http://127.0.0.1:27810/admin> | knowledge console |
| <http://127.0.0.1:27810/thx01> | THX-01 console — test the decision model directly |
| <http://127.0.0.1:27810/health> | health |

Full container build (demo day):

```powershell
scripts\upgrade.ps1
```

Team workflow — branches, reviews, agent rules: **[docs/CONTRIBUTING.md](docs/CONTRIBUTING.md)**.

---

## Commands

| Command | What it does |
|---|---|
| `scripts\setup.ps1` | First run on a new laptop: toolchain check, Docker, `.env`, keys, DB, `uv sync`, launch |
| `scripts\start.ps1` | Daily start, API + worker (`-Pull` to fast-forward first, `-Fast` to skip `uv sync`) |
| `scripts\stop.ps1` | Stop the app and the database, keep the volume |
| `START-BLOO.cmd` / `STOP-BLOO.cmd` | Double-click wrappers for the two above |
| `scripts\dev.ps1` | Same as start, plus the full port check |
| `scripts\upgrade.ps1` | `git pull` → rebuild image → migrate → restart → sync content |
| `scripts\sync.ps1` | Re-scan `content/` + `data/uploads`, ingest only what changed |
| `scripts\seed.ps1` | Load the demo corpus |
| `scripts\check-ports.ps1` | Refuse to start if 27432/27810 belong to another project |
| `scripts\protect-main.ps1` | Apply branch protection to `main` (needs `gh auth login`, once) |
| `scripts\check-halx.ps1` | Verify the HAL-X key against `/v1/models`; explains 401 vs 403 |
| `scripts\check-llm.ps1` | Verify the chat LLM base URL + key with a one-token request |
| `scripts\fetch-pdfium.ps1` | Install the native PDFium library into `data/pdfium/` |
| `uv run python -m bloo.worker` | Run the ingestion worker (claims jobs from Postgres) |
| `uv run python -m bloo.eval --suite retrieval` | Retrieval metrics: hit@5, recall@10, MRR, refusal accuracy |
| `uv run python -m bloo.eval --suite generation` | Generation metrics: faithfulness, answer relevance, citation precision |
| `uv run ruff check py` · `uv run pyright` · `uv run pytest -q` | Lint, type-check, unit tests |
| `scripts\make-test-pdfs.ps1` | Generate synthetic campus PDFs for testing |
| `scripts\smoke-wp02.ps1` | End-to-end ingestion test: 30 uploads, dedupe, delete, crash recovery |
| `scripts\smoke-wp03.ps1` | Retrieval + answering: hit@5, verbatim citations, refusals, SSE, p95 |
| `scripts\smoke-wp05.ps1` | Admin console: sync, filters, chunks, publish, re-ingest, delete guard |
| `scripts\test-thx01.ps1` | Send a real Bloo-shaped request to the self-hosted THX-01 sidecar |
| `scripts\start-thx01.ps1` | Run THX-01 as a host process (recommended; avoids Docker/WSL memory) |
| `scripts\reset-db.ps1` | Wipe local data and re-run migrations (fixes a checksum mismatch) |
| `uv run pytest -q` | Unit tests (chunker, parsers, prompt, citations, config) |

---

## Evaluation

WP-07 measures retrieval and generation instead of guessing. The golden set is
`eval/golden.yaml`: 20 starter questions over the five seed documents, to be grown towards
150 as the corpus grows.

```powershell
# Retrieval only: no LLM, no THX-01, runs in milliseconds.
uv run python -m bloo.eval --suite retrieval

# Generation: the real pipeline plus THX-01 faithfulness; needs a working chat LLM.
uv run python -m bloo.eval --suite generation
uv run python -m bloo.eval --suite generation --no-thx   # offline / CI

# Record the committed baseline, then fail on a hit@5 drop greater than 0.05.
uv run python -m bloo.eval --suite retrieval --update-baseline
uv run python -m bloo.eval --suite retrieval --check
```

The chat model only needs to be OpenAI-compatible. NVIDIA NIM works on the free tier:
`LLM_BASE_URL=https://integrate.api.nvidia.com/v1`, `LLM_MODEL=minimaxai/minimax-m3.1-flash`
and `LLM_DISABLE_THINKING=1` (NIM reasoning models otherwise spend the whole token
budget thinking and return an empty answer). `scripts\check-llm.ps1` verifies the trio.

Each run writes `eval/snapshots/<suite>-<utc>.json` and prints a
`metric  previous → current  Δ` table. Baseline targets: **hit@5 ≥ 0.85**, **MRR ≥ 0.7**.

With only five published documents the retrieval ranks saturate (hit@5 1.0, MRR 1.0), so
treat the current baseline as a wiring check, not a quality claim. The useful signal is
**refusal accuracy 0.80**: all four out-of-corpus questions scored 0.54–0.67 similarity,
above the 0.40 cutoff, so retrieval alone would answer them. The generation suite measures
the real refusal decision, plus faithfulness, answer relevance and citation precision.

With the NIM chat model (`minimaxai/minimax-m3.1-flash`, thinking off) and the THX-01
sidecar for faithfulness, the generation baseline is **refusal accuracy 1.00**,
**faithfulness 0.86**, **answer relevance 0.84**, **citation precision 1.00** over the
same 20 questions. The four out-of-corpus questions are refused by the model even though
retrieval scores them above the cutoff.

---

## Team workflow

`main` is always demo-able. One work package per branch, PR, review by `@megharammm`, squash
merge. CI runs `ruff + pyright + pytest` on every PR.

```
main
 └── wp-03-retrieval   ← your branch
      └── PR → review → squash
```

Agents may branch, commit and open PRs. They may **not** push to `main`, force-push a branch
under review, merge their own PR, or touch `D:\Trivya-Data-Pipeline`.

Full rules: **[docs/CONTRIBUTING.md](docs/CONTRIBUTING.md)**.

---

## Ports — do not change

| Service | Port |
|---|---|
| Postgres (`blooai-db`) | **27432** |
| App (`blooai-app`) | **27810** |
| THX-01 sidecar (`blooai-thx01`), optional | **27812** |

Compose project is pinned to `blooai`. Never run `docker compose` without `-p blooai`,
and never run `docker system prune` — `D:\Trivya-Data-Pipeline` shares this machine.

---

## Stack

| Layer | Choice |
|---|---|
| HTTP + UI | FastAPI + Jinja2 + htmx (no JS framework) |
| DB + vectors | Postgres 16 + pgvector (HNSW) |
| Lexical search | `tsvector` + `websearch_to_tsquery` + RRF |
| Embeddings | fastembed (ONNX) · `bge-small-en-v1.5` · 384 d · CPU |
| Routing / rerank / citations | HAL-X **THX-01** (typed decisions, ~10 ms) |
| Generation | OpenAI-compatible chat API, streamed |
| Queue | Postgres `SKIP LOCKED`, `python -m bloo.worker` |
| Eval | ✅ P7 · retrieval + generation metrics, snapshots, regression check |

Steady-state RAM ≈ 510 MB with API + worker (each holds an ONNX embedding session).

---

## Status

| Phase | State |
|---|---|
| P0 scaffold — schema, compose, UI shells, scripts | ✅ done |
| P1 parsing (`py/bloo/parse`) | ✅ done |
| P2 ingestion + queue | ✅ done |
| P3 retrieval + THX-01 + chat | ✅ done |
| P4 chat UI | ✅ done |
| P5 admin console | ✅ done |
| P6 crawler | ✅ httpx + robots.txt, URL sources, change detection |
| P7 eval | ✅ 20-question baseline committed; generation: faithfulness 0.86, citation precision 1.00 |
| P8 hardening + demo | ⬜ |
| Python runtime parity (port) | ✅ smokes 14/14 · 22/22 · 20/20 |

Work package detail, acceptance criteria and the agent protocol: **[PLAYBOOK.md](PLAYBOOK.md)**.

Crawler acceptance runs against the local database and a temporary `http.server` site:

```powershell
uv run pytest py/tests/test_crawl.py -q
```

The unit tests run anywhere; the local-site tests skip when `blooai-db` is not
reachable.

---

## Repository

```
py/bloo/core       config · db · migrations       ✅ runtime
py/bloo/parse      parsers (pdfium/docx/html)      ✅ runtime
py/bloo/ingest     chunker · queue · storage · pipeline ✅ runtime
py/bloo/rag        embed · retrieve · thx · llm    ✅ runtime
py/bloo/api        FastAPI app + routes            ✅ runtime
py/bloo/worker.py  ingest loop                     ✅ runtime
templates/         Jinja2 pages
migrations/        schema (plain SQL, applied by py/bloo/core/db.py)
eval/              golden set, baseline, snapshots
content/seed/      demo corpus (git LFS)
data/              runtime files (gitignored)
```

---

## Known limitations (v1, by design)

Single admin, no auth. English only. No OCR (scanned PDFs are not indexed). No per-document
ACLs. Table extraction is heuristic, not Docling-grade. All of these are documented and
argued in the report rather than hidden.
