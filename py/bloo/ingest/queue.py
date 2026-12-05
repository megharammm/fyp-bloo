"""Postgres job queue. `SELECT ... FOR UPDATE SKIP LOCKED`, no Redis."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg

MAX_ATTEMPTS = 3


async def enqueue(
    pool: asyncpg.Pool,
    kind: str,
    document_id: UUID | None,
    payload: dict[str, Any] | None = None,
) -> UUID:
    import json

    return await pool.fetchval(
        "insert into jobs (kind, document_id, payload) values ($1, $2, $3::jsonb) returning id",
        kind,
        document_id,
        json.dumps(payload or {}),
    )


async def claim(pool: asyncpg.Pool) -> asyncpg.Record | None:
    return await pool.fetchrow(
        """
        update jobs
           set state = 'running',
               started_at = now(),
               attempts = attempts + 1,
               stage = 'claimed'
         where id = (
               select id from jobs
                where state = 'queued'
                order by created_at
                limit 1
                for update skip locked
         )
        returning id, kind, document_id, state, progress, stage, attempts, error,
                  created_at, started_at, finished_at
        """
    )


async def set_progress(pool: asyncpg.Pool, job_id: UUID, pct: int, stage: str) -> None:
    await pool.execute(
        "update jobs set progress = $2, stage = $3 where id = $1",
        job_id,
        max(0, min(100, pct)),
        stage,
    )


async def complete(pool: asyncpg.Pool, job_id: UUID) -> None:
    await pool.execute(
        "update jobs set state = 'done', progress = 100, stage = 'done', finished_at = now() "
        "where id = $1",
        job_id,
    )


async def fail(pool: asyncpg.Pool, job_id: UUID, error: str) -> bool:
    """Mark a job failed. Returns True when it will be retried."""
    attempts = await pool.fetchval("select attempts from jobs where id = $1", job_id)
    if attempts < MAX_ATTEMPTS:
        await pool.execute(
            "update jobs set state = 'queued', stage = 'retry', error = $2, started_at = null "
            "where id = $1",
            job_id,
            error,
        )
        return True

    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "update jobs set state = 'failed', stage = 'failed', error = $2, finished_at = now() "
            "where id = $1",
            job_id,
            error,
        )
        await conn.execute(
            "update documents set status = 'failed', error = $2, updated_at = now() "
            "where id = (select document_id from jobs where id = $1)",
            job_id,
            error,
        )
    return False


async def requeue_orphans(pool: asyncpg.Pool) -> int:
    result = await pool.execute(
        "update jobs set state = 'queued', stage = 'requeued', started_at = null "
        "where state = 'running'"
    )
    try:
        return int(result.split()[-1])
    except (ValueError, IndexError):
        return 0
