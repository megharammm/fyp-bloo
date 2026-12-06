"""CLI for the evaluation harness.

    uv run python -m bloo.eval --suite retrieval
    uv run python -m bloo.eval --suite generation --no-thx
    uv run python -m bloo.eval --suite retrieval --check
    uv run python -m bloo.eval --suite generation --check --metric faithfulness

Snapshots are written to `eval/snapshots/<suite>-<utc>.json`. The table compares
the new run with the previous snapshot of the same suite. `--check` compares one
metric with `eval/baseline.json` and exits 1 on a drop greater than 0.05. The
default metric is `hit@5` for retrieval and `faithfulness` for generation.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

from bloo.core.config import load_config
from bloo.core.db import connect
from bloo.eval.generation import run_generation
from bloo.eval.golden import load_golden
from bloo.eval.report import (
    baseline_regression,
    previous_snapshot,
    print_table,
    read_json,
    snapshot_path,
    utc_iso,
    utc_stamp,
    write_json,
)
from bloo.eval.retrieval import run_retrieval
from bloo.rag.embed import build
from bloo.rag.llm import LlmClient
from bloo.rag.thx import ThxClient

ROOT = Path(__file__).resolve().parents[3]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m bloo.eval")
    parser.add_argument("--suite", choices=("retrieval", "generation"), required=True)
    parser.add_argument("--golden", type=Path, default=ROOT / "eval" / "golden.yaml")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--baseline", type=Path, default=ROOT / "eval" / "baseline.json")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--no-thx", action="store_true", help="skip THX-01 faithfulness")
    parser.add_argument("--check", action="store_true", help="fail on a metric regression")
    parser.add_argument(
        "--metric",
        default=None,
        help="metric for --check (default: hit@5 retrieval, faithfulness generation)",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="record this run as the committed baseline",
    )
    return parser


async def _run(args: argparse.Namespace) -> int:
    cfg = load_config()
    questions = load_golden(args.golden)
    pool = await connect(cfg.database_url)
    try:
        corpus_row = await pool.fetchrow(
            """
            select (select count(*) from documents where status = 'published') as documents,
                   (select count(*) from searchable_chunks) as chunks
            """
        )
        corpus = {
            "documents": int(corpus_row["documents"]),
            "chunks": int(corpus_row["chunks"]),
        }

        embedder = build(cfg)
        suite_started = time.perf_counter()
        if args.suite == "retrieval":
            result = await run_retrieval(pool, cfg, embedder, questions, args.limit)
            metrics: dict[str, float | None] = dict(result.metrics)
            rows = result.rows
        else:
            llm = LlmClient.from_config(cfg)
            thx = ThxClient(cfg, enabled=not args.no_thx)
            metrics, rows = await run_generation(
                pool,
                cfg,
                embedder,
                thx,
                llm,
                questions,
                use_thx=not args.no_thx,
                limit=args.limit,
            )
        elapsed_ms = int((time.perf_counter() - suite_started) * 1000)

        out = args.out or snapshot_path(ROOT / "eval" / "snapshots", args.suite, utc_stamp())
        payload: dict[str, object] = {
            "suite": args.suite,
            "created_at": utc_iso(),
            "elapsed_ms": elapsed_ms,
            "corpus": corpus,
            "metrics": metrics,
            "questions": rows,
        }
        write_json(out, payload)

        print(f"suite     {args.suite}")
        print(f"corpus    {corpus['documents']} published documents, {corpus['chunks']} chunks")
        print(f"golden    {len(questions)} questions")
        print(f"snapshot  {out}")
        print(f"elapsed   {elapsed_ms} ms for {len(rows)} questions")
        print()

        previous = previous_snapshot(ROOT / "eval" / "snapshots", args.suite, exclude=out)
        print_table(metrics, previous)

        if args.update_baseline:
            baseline: dict[str, object] = {}
            if args.baseline.exists():
                loaded = read_json(args.baseline)
                if isinstance(loaded, dict):
                    baseline = loaded
            baseline[args.suite] = {
                "created_at": payload["created_at"],
                "corpus": corpus,
                "metrics": metrics,
            }
            write_json(args.baseline, baseline)
            print(f"\nbaseline  updated {args.suite} in {args.baseline}")

        if args.check:
            if not args.baseline.exists():
                print("\ncheck     no baseline committed; nothing to compare")
                return 0
            loaded = read_json(args.baseline)
            suite_base = loaded.get(args.suite) if isinstance(loaded, dict) else None
            if not isinstance(suite_base, dict):
                print(f"\ncheck     no {args.suite} baseline; nothing to compare")
                return 0
            metric = args.metric or (
                "faithfulness" if args.suite == "generation" else "hit@5"
            )
            ok, message = baseline_regression(metrics, suite_base, metric)
            print(f"\ncheck     {'PASS' if ok else 'FAIL'}  {message}")
            return 0 if ok else 1

        return 0
    finally:
        await pool.close()


def main() -> int:
    args = _parser().parse_args()
    try:
        return asyncio.run(_run(args))
    except (RuntimeError, ValueError) as error:
        print(f"eval: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
