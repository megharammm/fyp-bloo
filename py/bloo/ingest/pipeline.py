"""The ingestion job: parse -> chunk -> embed -> store."""

from __future__ import annotations

from uuid import UUID

import asyncpg

from bloo.core.config import Config
from bloo.ingest.chunk import Chunk, ChunkOptions, chunk_blocks
from bloo.ingest.queue import set_progress
from bloo.parse import Format, parse
from bloo.rag.embed import Embedder


async def process(
    pool: asyncpg.Pool,
    cfg: Config,
    embedder: Embedder,
    job: asyncpg.Record | dict,
) -> None:
    document_id: UUID | None = job["document_id"]
    if document_id is None:
        raise RuntimeError("job has no document_id")
    job_id: UUID = job["id"]

    row = await pool.fetchrow(
        "select coalesce(file_path, '') as relative, kind from documents where id = $1",
        document_id,
    )
    if row is None:
        raise RuntimeError(f"document {document_id} not found")
    relative, kind = row["relative"], row["kind"]
    if not relative:
        raise RuntimeError(f"document {document_id} has no stored file")

    await set_progress(pool, job_id, 5, "reading")
    path = cfg.data_dir / relative
    data = path.read_bytes()

    await set_progress(pool, job_id, 15, "parsing")
    fmt = Format.from_hint(kind)
    if fmt is None:
        raise RuntimeError(f"unsupported document kind {kind!r}")
    parsed = parse(data, fmt)

    if not parsed.blocks:
        raise RuntimeError(
            "no extractable text - the file is probably a scanned image (OCR not enabled)"
        )

    await set_progress(pool, job_id, 40, "chunking")
    chunks = chunk_blocks(parsed.blocks, ChunkOptions())
    if not chunks:
        raise RuntimeError("parser produced blocks but the chunker produced nothing")

    await set_progress(pool, job_id, 55, "embedding")
    vectors = await embedder.embed_documents([chunk.text for chunk in chunks])
    if len(vectors) != len(chunks):
        raise RuntimeError(
            f"embedder returned {len(vectors)} vectors for {len(chunks)} chunks"
        )
    for vector in vectors:
        if len(vector) != cfg.embed_dim:
            raise RuntimeError(
                f"embedding has {len(vector)} dimensions, schema expects {cfg.embed_dim}"
            )

    await set_progress(pool, job_id, 85, "writing")
    await write_chunks(
        pool, document_id, chunks, vectors, parsed.page_count, parsed.title
    )

    await set_progress(pool, job_id, 100, "done")


async def write_chunks(
    pool: asyncpg.Pool,
    document_id: UUID,
    chunks: list[Chunk],
    vectors: list[list[float]],
    page_count: int,
    title: str | None,
) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("delete from chunks where document_id = $1", document_id)

        for ordinal, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True)):
            await conn.execute(
                """
                insert into chunks
                    (document_id, ord, text, section_path, page_from, page_to,
                     chunk_type, token_count, embedding)
                values ($1, $2, $3, $4, $5, $6, $7, $8, $9::vector)
                """,
                document_id,
                ordinal,
                chunk.text,
                chunk.section_path,
                chunk.page_from,
                chunk.page_to,
                chunk.chunk_type,
                chunk.token_count,
                vector_literal(vector),
            )

        await conn.execute(
            """
            update documents
               set status = 'ready',
                   page_count = $2,
                   title = coalesce($3, title),
                   error = null,
                   updated_at = now()
             where id = $1
            """,
            document_id,
            page_count,
            title,
        )


def vector_literal(vector: list[float]) -> str:
    parts: list[str] = []
    for value in vector:
        if value != value or value in (float("inf"), float("-inf")):
            value = 0.0
        parts.append(repr(float(value)))
    return "[" + ",".join(parts) + "]"
