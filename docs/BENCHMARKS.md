# Benchmarks

Measured on the local demo stack. Every number below was produced by
`scripts\bench.ps1`; there are no estimates or placeholders.

- Date: 2026-12-06 08:11 UTC
- Commit: `9021929`
- Host: Intel(R) Core(TM) i7-8665U CPU @ 1.90GHz, 23.8 GB RAM
- Corpus: 18 published documents, 106 chunks
- LLM: minimaxai/minimax-m3.1-flash via NVIDIA NIM (network latency dominates first token)
- Runs: 5 samples per question for route/embed/retrieve/prompt, 8 questions x 3 samples for SSE
- Re-ingest of the whole corpus: 8.2 s

## RAM

| Component | Idle (MB) | Peak during ingest (MB) |
|---|---:|---:|
| Postgres (`blooai-db` container) | 47.7 | 47.8 |
| App + worker (`blooai-app` container) | 545.2 | 545.2 |
| **Total** | 592.9 | 593.0 |

Both containers were measured with `docker stats --no-stream`.

## Latency

All values in milliseconds. `route` is the THX-01 decision call, `embed` the
bge-small query embedding, `retrieve` the single hybrid SQL statement (dense +
lexical + RRF fusion), `prompt` the prompt assembly, and `prepare` the real
concurrent route+retrieve path. `first token` and `total` are measured over
SSE against `/api/chat` and include the model call.

| Phase | p50 | p95 | min | max |
|---|---:|---:|---:|---:|
| route | 546.3 | 614.4 | 442.4 | 699.0 |
| embed | 10.4 | 11.7 | 8.2 | 12.6 |
| retrieve | 5.7 | 8.1 | 4.9 | 9.5 |
| prompt | 0.0 | 0.1 | 0.0 | 0.1 |
| prepare | 557.9 | 609.5 | 520.0 | 609.5 |
| first token (SSE) | 1716.0 | 30421.8 | 906.2 | 42173.9 |
| total (SSE) | 2165.1 | 33686.3 | 1108.5 | 42928.0 |

There is no separate rerank stage in this design. Dense and lexical candidates
are fused by Reciprocal Rank Fusion inside the retrieval SQL, so rerank cost is
included in `retrieve` rather than reported as a separate row.

## Index size

| Relation | Size |
|---|---:|
| `chunks` (table + indexes + TOAST) | 0.77 MB |
| `documents` (table + indexes + TOAST) | 0.19 MB |
| Whole database | 9.04 MB |

Index size is measured on the seeded corpus before the re-ingest stress pass,
so it describes the demo database, not the temporary duplicate versions that
re-ingest leaves behind.

## Notes

- The free NVIDIA NIM tier is rate limited (40 rpm). The client retries 429/503
  with `Retry-After`; an occasional retry inflates the first-token p95.
- Retrieval is fast relative to generation: the model call, not Postgres, sets
  the p95 for total latency.
- Peak ingest RAM covers parsing, chunking and embedding of every seed document
  in one worker pass.
