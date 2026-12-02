"""Hybrid retrieval against Postgres.

Dense (pgvector cosine) and lexical (`tsvector`) candidates are fused with
Reciprocal Rank Fusion in one SQL statement. The SQL is the same string as the
Rust implementation; an ORM must not rewrite it.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import asyncpg


@dataclass(slots=True)
class RetrievedChunk:
    id: UUID
    document_id: UUID
    text: str
    section_path: str
    page_from: int | None
    page_to: int | None
    title: str
    kind: str
    canonical_url: str | None
    rrf: float
    similarity: float


def vector_literal(vector: list[float]) -> str:
    parts: list[str] = []
    for value in vector:
        if value != value or value in (float("inf"), float("-inf")):
            value = 0.0
        parts.append(repr(float(value)))
    return "[" + ",".join(parts) + "]"


HYBRID_SQL = r"""
with q as (
    select $1::vector(384) as dense, $2::text as lex
),
dense as (
    select c.id,
           1 - (c.embedding <=> q.dense) as sim,
           row_number() over (order by c.embedding <=> q.dense) as rank
      from searchable_chunks c, q
     order by c.embedding <=> q.dense
     limit 40
),
lex as (
    select c.id,
           row_number() over (
               order by ts_rank_cd(c.tsv, websearch_to_tsquery('simple', q.lex)) desc
           ) as rank
      from searchable_chunks c, q
     where c.tsv @@ websearch_to_tsquery('simple', q.lex)
     order by ts_rank_cd(c.tsv, websearch_to_tsquery('simple', q.lex)) desc
     limit 40
),
fused as (
    select id, sum(1.0 / (60 + rank)) as rrf
      from (select id, rank from dense union all select id, rank from lex) u
     group by id
)
select c.id, c.document_id, c.text, c.section_path, c.page_from, c.page_to,
       c.title, c.kind, c.canonical_url,
       f.rrf::float8 as rrf,
       coalesce(d.sim, 0)::float8 as sim
  from fused f
  join searchable_chunks c on c.id = f.id
  left join dense d on d.id = f.id
 order by f.rrf desc
 limit $3
"""


async def hybrid_search(
    pool: asyncpg.Pool,
    query: str,
    embedding: list[float],
    limit: int,
) -> list[RetrievedChunk]:
    rows = await pool.fetch(HYBRID_SQL, vector_literal(embedding), query, limit)
    return [
        RetrievedChunk(
            id=row["id"],
            document_id=row["document_id"],
            text=row["text"],
            section_path=row["section_path"],
            page_from=row["page_from"],
            page_to=row["page_to"],
            title=row["title"],
            kind=row["kind"],
            canonical_url=row["canonical_url"],
            rrf=row["rrf"],
            similarity=row["sim"],
        )
        for row in rows
    ]
