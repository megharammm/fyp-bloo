"""Latency benchmark for the live stack (WP-08).

    uv run python -m bloo.eval.bench --runs 10
    uv run python -m bloo.eval.bench --runs 10 --json --out eval/bench.json

Every number comes from the running stack: route (THX-01 or local), embedding,
hybrid retrieval (dense + lexical + RRF in one SQL statement), prompt assembly,
and the streaming HTTP endpoint. There is no separate rerank stage in this
design; RRF fusion happens inside the retrieval query and is measured there.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from pathlib import Path
from typing import Any

import httpx

from bloo.core.config import load_config
from bloo.core.db import connect
from bloo.rag.embed import build
from bloo.rag.prompt import user_prompt
from bloo.rag.retrieve import prepare
from bloo.rag.store import hybrid_search
from bloo.rag.thx import ThxClient

ROOT = Path(__file__).resolve().parents[3]

QUESTIONS = (
    "What is the hostel fee per semester?",
    "How many books can an undergraduate borrow?",
    "When does the revaluation window open?",
    "Which bus route goes to the north campus?",
    "What are the mess timings?",
    "What is the deadline for the merit scholarship?",
    "When do end semester examinations begin?",
    "How often does the campus shuttle run?",
)


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return round(ordered[rank - 1], 1)


def summarise(values: list[float]) -> dict[str, float | None]:
    return {
        "n": len(values),
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "min": round(min(values), 1) if values else None,
        "max": round(max(values), 1) if values else None,
    }


async def _sse_once(
    client: httpx.AsyncClient, url: str, question: str
) -> tuple[float | None, float, dict[str, Any] | None]:
    started = time.perf_counter()
    first: float | None = None
    done: dict[str, Any] | None = None
    async with client.stream(
        "POST", url, json={"question": question, "stream": True}
    ) as response:
        response.raise_for_status()
        event = ""
        async for line in response.aiter_lines():
            line = line.strip()
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                payload = line.split(":", 1)[1].strip()
                if event == "token" and first is None:
                    first = (time.perf_counter() - started) * 1000
                elif event == "done":
                    done = json.loads(payload)
    total = (time.perf_counter() - started) * 1000
    return first, total, done


async def run(runs: int, base_url: str) -> dict[str, Any]:
    cfg = load_config()
    pool = await connect(cfg.database_url)
    try:
        corpus_row = await pool.fetchrow(
            """
            select (select count(*) from documents where status = 'published') as documents,
                   (select count(*) from searchable_chunks) as chunks
            """
        )
        index_row = await pool.fetchrow(
            """
            select pg_total_relation_size('chunks') as chunks_bytes,
                   pg_total_relation_size('documents') as documents_bytes,
                   pg_database_size(current_database()) as database_bytes
            """
        )
        corpus = {
            "documents": int(corpus_row["documents"]),
            "chunks": int(corpus_row["chunks"]),
        }
        index = {
            "chunks_bytes": int(index_row["chunks_bytes"]),
            "documents_bytes": int(index_row["documents_bytes"]),
            "database_bytes": int(index_row["database_bytes"]),
        }

        embedder = build(cfg)
        thx = ThxClient(cfg)

        # Warm up every path once; a cold fastembed load is not a latency sample.
        warm = await embedder.embed_query(QUESTIONS[0])
        await hybrid_search(pool, QUESTIONS[0], warm, 40)
        await thx.route(QUESTIONS[0])
        await prepare(pool, cfg, embedder, thx, QUESTIONS[0])

        phases: dict[str, list[float]] = {
            "route": [],
            "embed": [],
            "retrieve": [],
            "prompt": [],
            "prepare": [],
        }
        for question in QUESTIONS:
            for _ in range(runs):
                started = time.perf_counter()
                await thx.route(question)
                phases["route"].append((time.perf_counter() - started) * 1000)

                started = time.perf_counter()
                embedding = await embedder.embed_query(question)
                phases["embed"].append((time.perf_counter() - started) * 1000)

                started = time.perf_counter()
                hits = await hybrid_search(pool, question, embedding, 40)
                phases["retrieve"].append((time.perf_counter() - started) * 1000)

                started = time.perf_counter()
                user_prompt(question, hits[: cfg.context_chunks])
                phases["prompt"].append((time.perf_counter() - started) * 1000)

            started = time.perf_counter()
            await prepare(pool, cfg, embedder, thx, question)
            phases["prepare"].append((time.perf_counter() - started) * 1000)

        # All eight questions give a 24-sample tail at the default runs=3.
        # Count each request once: the server-reported first_token_ms is the
        # same measurement as the client-side one and would double-weight an
        # outlier.
        http_questions = QUESTIONS
        first_token: list[float] = []
        total: list[float] = []
        async with httpx.AsyncClient(timeout=180.0) as client:
            for question in http_questions:
                for _ in range(max(1, min(runs, 3))):
                    first, elapsed, _done = await _sse_once(
                        client, f"{base_url.rstrip('/')}/api/chat", question
                    )
                    if first is not None:
                        first_token.append(first)
                    total.append(elapsed)

        return {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "base_url": base_url,
            "corpus": corpus,
            "index": index,
            "phase_ms": {name: summarise(values) for name, values in phases.items()},
            "http_ms": {
                "first_token": summarise(first_token),
                "total": summarise(total),
            },
            "raw": {name: [round(v, 1) for v in values] for name, values in phases.items()}
            | {"first_token": [round(v, 1) for v in first_token]},
        }
    finally:
        await pool.close()


def _print_table(result: dict[str, Any]) -> None:
    print(f"corpus    {result['corpus']['documents']} documents, "
          f"{result['corpus']['chunks']} chunks")
    print(f"index     chunks {result['index']['chunks_bytes'] / 1024 / 1024:.1f} MB, "
          f"database {result['index']['database_bytes'] / 1024 / 1024:.1f} MB")
    print()
    print(f"{'phase':<14}{'p50 ms':>10}{'p95 ms':>10}{'min':>10}{'max':>10}")
    for name, stats in result["phase_ms"].items():
        print(f"{name:<14}{stats['p50']:>10}{stats['p95']:>10}"
              f"{stats['min']:>10}{stats['max']:>10}")
    for name, stats in result["http_ms"].items():
        print(f"{name:<14}{stats['p50']:>10}{stats['p95']:>10}"
              f"{stats['min']:>10}{stats['max']:>10}")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m bloo.eval.bench")
    parser.add_argument("--runs", type=int, default=5, help="samples per question")
    parser.add_argument("--base-url", default="http://127.0.0.1:27810")
    parser.add_argument("--json", action="store_true", help="print JSON only")
    parser.add_argument("--out", type=Path, default=None, help="also write JSON here")
    args = parser.parse_args()

    result = asyncio.run(run(args.runs, args.base_url))
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        _print_table(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
