# Known limitations

This page owns the gaps instead of hiding them. Each item says what is missing,
why it matters, and what the workaround is today.

_Last updated: 2026-12-06._

## Product scope

- **Single admin, no accounts.** The knowledge console at `/admin` has no login
  and no roles. Anyone who can reach port 27810 can upload, publish or delete
  documents. Bloo is designed to run on a trusted laptop or behind an
  authenticating reverse proxy; it is not safe to expose directly to a network.
- **No per-user access control (ACL).** Every published document is visible to
  every user. There is no faculty/student split, no department scoping and no
  way to mark a document "staff only". The only gate is `status = 'published'`.
- **English only.** The prompt, the refusal phrases and the embedding model
  (`BAAI/bge-small-en-v1.5`) are English-first. Hindi or mixed-language
  questions will retrieve poorly even when the source text is English.
- **No conversation memory.** Each question is answered on its own. Follow-ups
  such as "and for postgraduates?" are treated as fresh questions and usually
  refused. The chat history is stored for review, not fed back to the model.
- **Citations are text, never files.** Students see a quoted passage, the
  document title and the section or page label. Source PDFs are deliberately
  never served (AGENTS.md rule 5). There is no "open the original" link for
  uploaded files.

## Ingestion

- **No OCR.** Scanned PDFs and photographs produce no text, so they ingest as
  empty documents. `pypdfium2` extracts an embedded text layer only.
- **Table fidelity depends on the PDF.** `pypdfium2` returns text in reading
  order, not cell order. Simple tables survive; merged cells, multi-column
  layouts and rotated text can interleave columns. Markdown and HTML sources
  keep their tables and are the safer choice for fee schedules.
- **Crawling is polite but basic.** The crawler honours `robots.txt`, waits one
  second between requests and follows allow/deny regexes, but it does not run
  JavaScript, log in, or parse sitemaps. A department site rendered client-side
  will crawl as an empty shell.
- **Sync is manual or on demand.** `content/` is scanned when someone presses
  "Sync content folder" or calls `/api/admin/sync`. There is no cron, no file
  watcher and no webhook. A changed PDF is picked up on the next sync.
- **No upload size or page limit.** A very large PDF can occupy the worker for a
  long time. The queue retries a failed job three times, then marks the document
  `failed`; there is no per-source timeout.

## Retrieval and answering

- **The demo corpus is small.** Eighteen documents and 106 chunks still make
  `hit@5` look perfect: with so few chunks, almost everything is in the top five.
  Treat the retrieval score as a smoke signal, not a benchmark. The 150-question
  golden set is written by the team against the same corpus, so it measures
  regressions rather than the distribution of real student questions.
- **hit@5 is document-level, the prompt is chunk-level.** The generator sees
  only the top four chunks. A document can rank in the top five while the chunk
  that actually answers the question is not in the prompt; the model then
  refuses a question the corpus can answer. One of the 150 golden questions
  fails exactly this way.
- **No cross-encoder reranker.** Dense and lexical candidates are fused with
  Reciprocal Rank Fusion in one SQL statement. RRF is cheap and robust, but it
  cannot re-read a passage the way a cross-encoder can. A reranker is the first
  quality upgrade to consider at larger corpus sizes.
- **One similarity threshold for everything.** `MIN_SIMILARITY = 0.40` is tuned
  on the seed corpus. A paraphrased question can fall below it and be refused
  even when the answer exists; an unrelated question can occasionally clear it.
- **Refusal is phrase-based.** The pipeline treats an answer as a refusal when
  it contains "couldn't find that in the campus documents". A model that
  paraphrases the refusal differently would be scored as an answer.
- **The LLM is a network dependency.** The default provider is NVIDIA NIM's
  free tier: 40 requests per minute, occasional 429/503 responses and cold
  starts that have taken 15-25 seconds. The client retries with `Retry-After`,
  which hides throttling but cannot hide a slow first token. A local model is
  the long-term fix.
- **Offline mode covers ten questions.** When the model is unreachable and the
  admin toggle is on, the API serves one of ten cached answers. Every such
  answer is badged "Offline demo answer" in the chat and carries
  `meta.offline = true`. An uncached question still fails with HTTP 502 rather
  than inventing a reply.
- **THX-01 is optional.** Routing and faithfulness scoring use the local THX-01
  sidecar when it is up. If it is down, routing falls back to the local
  heuristic and faithfulness falls back to lexical overlap. The answer path
  still works, but the eval numbers are weaker evidence.

## Operations and security

- **No rate limiting.** `/api/chat` and `/api/feedback` accept unlimited
  requests. On a shared machine one client can exhaust the provider quota.
- **No CSRF protection or auth on the admin API.** The console assumes a
  trusted local network. Put it behind a reverse proxy with authentication
  before exposing it.
- **Chat history is kept indefinitely.** `conversations`, `messages` and
  `feedback` have no retention policy and no delete button in the UI. Removing
  data means SQL.
- **Single Postgres, no HA and no backup job.** The stack is one container with
  one volume (`blooai_pgdata`). `scripts/reset-db.ps1` is destructive. There is
  no scheduled `pg_dump`.
- **HNSW index is built for small data.** The vector index uses `m = 16,
  ef_construction = 64`, which is fine for thousands of chunks. At hundreds of
  thousands, rebuild parameters and `ef_search` need tuning.
- **Local-only defaults.** The API binds `127.0.0.1:27810`, Postgres binds
  `27432`, and the compose project is pinned to `blooai`. This is deliberate
  isolation for a laptop demo, not a production deployment.

## Evaluation

- **The golden set is self-authored.** It has 150 questions with a 60/30/10
  lookup / procedure / refusal mix, but the team wrote both the corpus and the
  questions. It is a regression gate; real student questions will be harder and
  more varied, so generation metrics still have wide error bars.
- **Generation scoring is partly automatic.** Faithfulness uses THX-01 when
  available and lexical overlap otherwise; relevance is an embedding-similarity
  proxy. Neither replaces a human reading the answers.
- **No load test.** Latency numbers in `docs/BENCHMARKS.md` are single-user
  samples. Concurrent users will queue on the single worker and share the
  provider's rate limit.