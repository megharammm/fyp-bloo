"""Bloo AI worker: claims ingestion jobs and runs the pipeline."""

from __future__ import annotations

import asyncio
import logging
import time

from bloo.core.config import load_config
from bloo.core.db import connect, migrate
from bloo.ingest import pipeline, queue
from bloo.rag.embed import build

log = logging.getLogger("bloo.worker")


async def run() -> None:
    cfg = load_config()
    pool = await connect(cfg.database_url)
    try:
        await migrate(pool)
        embedder = build(cfg)
        log.info("worker ready embedder=%s dim=%s", embedder.name(), embedder.dim())

        requeued = await queue.requeue_orphans(pool)
        if requeued:
            log.warning("requeued %s orphaned jobs", requeued)

        while True:
            job = await queue.claim(pool)
            if job is None:
                await asyncio.sleep(0.5)
                continue

            started = time.perf_counter()
            log.info(
                "claimed job=%s kind=%s attempt=%s", job["id"], job["kind"], job["attempts"]
            )
            try:
                await pipeline.process(pool, cfg, embedder, job)
                await queue.complete(pool, job["id"])
                log.info(
                    "done job=%s ms=%s",
                    job["id"],
                    int((time.perf_counter() - started) * 1000),
                )
            except Exception as error:
                try:
                    retry = await queue.fail(pool, job["id"], str(error))
                except Exception as fail_error:
                    # A failure while recording a failure must not kill the worker.
                    retry = None
                    log.error(
                        "could not record failure job=%s error=%s", job["id"], fail_error
                    )
                log.warning(
                    "job failed job=%s retry=%s error=%s", job["id"], retry, error
                )
    finally:
        await pool.close()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(run())


if __name__ == "__main__":
    main()
