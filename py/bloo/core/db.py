"""Postgres pool and migrations.

Migrations are the existing sqlx files, byte-for-byte. The runner reuses
`_sqlx_migrations` so Rust and Python can alternate against one database, and it
refuses a migration whose checksum changed after it was applied (the Windows
line-ending bug that cost us a morning).
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from pathlib import Path

import asyncpg

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "migrations"


async def connect(database_url: str) -> asyncpg.Pool:
    return await asyncpg.create_pool(
        dsn=database_url,
        min_size=1,
        max_size=8,
        command_timeout=60,
    )


def _migration_files(directory: Path = MIGRATIONS_DIR) -> list[tuple[int, str, bytes]]:
    files: list[tuple[int, str, bytes]] = []
    for path in sorted(directory.glob("*.sql")):
        version = int(path.name.split("_", 1)[0])
        description = path.name.split("_", 1)[1].removesuffix(".sql")
        files.append((version, description, path.read_bytes()))
    return files


_MIGRATION_LOCK_KEY = 0x424C4F4F  # "BLOO" - one migrator at a time


async def migrate(pool: asyncpg.Pool, directory: Path = MIGRATIONS_DIR) -> None:
    async with pool.acquire() as conn:
        # The API and worker both call migrate() at startup; serialize them so a
        # container that starts both at once cannot race the DDL.
        await conn.execute("select pg_advisory_lock($1)", _MIGRATION_LOCK_KEY)
        try:
            await _migrate_locked(conn, directory)
        finally:
            await conn.execute("select pg_advisory_unlock($1)", _MIGRATION_LOCK_KEY)


async def _migrate_locked(
    conn: asyncpg.pool.PoolConnectionProxy, directory: Path
) -> None:
    await conn.execute(
        """
        create table if not exists _sqlx_migrations (
            version bigint primary key,
            description text not null,
            installed_on timestamptz not null default now(),
            success boolean not null,
            checksum bytea not null,
            execution_time bigint not null
        )
        """
    )

    applied = {
        row["version"]: bytes(row["checksum"])
        for row in await conn.fetch("select version, checksum from _sqlx_migrations")
    }

    for version, description, body in _migration_files(directory):
        checksum = hashlib.sha384(body).digest()
        if version in applied:
            if applied[version] != checksum:
                raise RuntimeError(
                    f"migration {version} was previously applied but has been modified"
                )
            continue

        started = time.perf_counter_ns()
        async with conn.transaction():
            await conn.execute(body.decode("utf-8"))
            await conn.execute(
                """
                insert into _sqlx_migrations
                    (version, description, success, checksum, execution_time)
                values ($1, $2, true, $3, $4)
                """,
                version,
                description,
                checksum,
                time.perf_counter_ns() - started,
            )


async def main() -> None:  # pragma: no cover - manual entrypoint
    from bloo.core.config import load_config

    cfg = load_config()
    pool = await connect(cfg.database_url)
    try:
        await migrate(pool)
        print("migrations applied")
    finally:
        await pool.close()


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(main())
