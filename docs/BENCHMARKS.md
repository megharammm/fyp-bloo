# Benchmarks

Measured on the local demo stack. Every number below was produced by
`scripts\bench.ps1`; there are no estimates or placeholders.

- Date: 2026-12-05 12:00 UTC
- Commit: `439c1a4`
- Host: Intel(R) Core(TM) i7-8665U CPU @ 1.90GHz, 23.8 GB RAM
- Corpus: 5 published documents, 26 chunks
- LLM: minimaxai/minimax-m3.1-flash via NVIDIA NIM (network latency dominates first token)
- Runs: 3 samples per question for route/embed/retrieve/prompt, 3 questions x 3 samples for SSE
- Re-ingest of the whole corpus: 4.4 s

## RAM

| Component | Idle (MB) | Peak during ingest (MB) |
|---|---:|---:|
| Postgres (`blooai-db` container) | 56.4 | 58.2 |
| App + worker (`blooai-app` container) | 494.0 | 507.7 |
| **Total** | 550.4 | 565.9 |

Both containers were measured with `docker stats --no-stream`.

## Latency

All values in milliseconds. `route` is the THX-01 decision call, `embed` the
bge-small query embedding, `retrieve` the single hybrid SQL statement (dense +
lexical + RRF fusion), `prompt` the prompt assembly, and `prepare` the real
concurrent route+retrieve path. `first token` and `total` are measured over
SSE against `/api/chat` and include the model call.

| Phase | p50 | p95 | min | max |
|---|---:|---:|---:|---:|
| route | 1064.7 | 1700.1 | 777.6 | 1947.0 |
| embed | 14.4 | 16.4 | 11.8 | 17.7 |
| retrieve | 7.4 | 10.4 | 5.8 | 35.2 |
| prompt | 0.1 | 0.1 | 0.1 | 0.1 |
| prepare | 1085.5 | 1358.7 | 926.2 | 1358.7 |
| first token (SSE) | 4741.0 | 11151.0 | 333.0 | 11151.0 |
| total (SSE) | 4973.5 | 12726.2 | 344.6 | 12726.2 |

There is no separate rerank stage in this design. Dense and lexical candidates
are fused by Reciprocal Rank Fusion inside the retrieval SQL, so rerank cost is
included in `retrieve` rather than reported as a separate row.

## Index size

| Relation | Size |
|---|---:|
| `chunks` (table + indexes + TOAST) | 0.46 MB |
| `documents` (table + indexes + TOAST) | 0.22 MB |
| Whole database | 9.09 MB |

## Notes

- The free NVIDIA NIM tier is rate limited (40 rpm). The client retries 429/503
  with `Retry-After`; an occasional retry inflates the first-token p95.
- Retrieval is fast relative to generation: the model call, not Postgres, sets
  the p95 for total latency.
- Peak ingest RAM covers parsing, chunking and embedding of every seed document
  in one worker pass.
