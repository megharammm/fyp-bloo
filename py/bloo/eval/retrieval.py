"""Retrieval suite: hit@5, recall@10, MRR and refusal accuracy.

No LLM and no THX-01 are involved. The refusal decision mirrors `prepare()`:
refuse when there are no hits or the best cosine similarity is below the
production threshold.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import asyncpg

from bloo.core.config import Config
from bloo.eval.golden import GoldenQuestion
from bloo.eval.metrics import (
    hit_at_k,
    mean,
    recall_at_k,
    reciprocal_rank,
    refusal_accuracy,
)
from bloo.rag.embed import Embedder
from bloo.rag.retrieve import MIN_SIMILARITY
from bloo.rag.store import hybrid_search


@dataclass(slots=True)
class RetrievalOut:
    metrics: dict[str, float]
    rows: list[dict[str, object]]


async def _document_ids(pool: asyncpg.Pool) -> dict[str, str]:
    """Map every stable document handle to its uuid.

    Golden rows may name a document by uuid, title, full path or file name, so
    the set can be written before ingestion assigns titles.
    """
    rows = await pool.fetch(
        "select id::text as id, title, file_path from documents where status = 'published'"
    )
    by_key: dict[str, str] = {}
    for row in rows:
        document_id = str(row["id"])
        by_key[document_id] = document_id
        by_key[str(row["title"])] = document_id
        file_path = row["file_path"]
        if file_path:
            by_key[str(file_path)] = document_id
            by_key[Path(str(file_path)).name] = document_id
    return by_key


def _resolve(question: GoldenQuestion, by_key: dict[str, str]) -> set[str]:
    out: set[str] = set()
    for doc in question.gold_docs:
        document_id = by_key.get(doc)
        if document_id is None:
            raise ValueError(
                f"{question.id}: gold document {doc!r} is not published in this database"
            )
        out.add(document_id)
    return out


async def run_retrieval(
    pool: asyncpg.Pool,
    cfg: Config,
    embedder: Embedder,
    questions: list[GoldenQuestion],
    limit: int | None = None,
) -> RetrievalOut:
    by_key = await _document_ids(pool)
    selected = questions[:limit] if limit else questions
    rows: list[dict[str, object]] = []
    predicted: list[bool] = []
    expected: list[bool] = []

    for question in selected:
        embedding = await embedder.embed_query(question.question)
        hits = await hybrid_search(pool, question.question, embedding, 40)

        ranked: list[str] = []
        seen: set[str] = set()
        for hit in hits:
            document_id = str(hit.document_id)
            if document_id not in seen:
                seen.add(document_id)
                ranked.append(document_id)

        best_similarity = max((hit.similarity for hit in hits), default=0.0)
        refused = not hits or best_similarity < MIN_SIMILARITY
        relevant = _resolve(question, by_key)
        top = ranked[:10]

        row: dict[str, object] = {
            "id": question.id,
            "question": question.question,
            "category": question.category,
            "should_refuse": question.should_refuse,
            "refused": refused,
            "best_similarity": round(best_similarity, 4),
            "gold_docs": sorted(relevant),
            "ranked_docs": top,
            "hit@5": hit_at_k(top, relevant, 5),
            "recall@10": recall_at_k(top, relevant, 10),
            "mrr": reciprocal_rank(top, relevant),
        }
        rows.append(row)
        predicted.append(refused)
        expected.append(question.should_refuse)

    answerable = [row for row in rows if not row["should_refuse"]]
    metrics = {
        "hit@5": mean([float(str(row["hit@5"])) for row in answerable]),
        "recall@10": mean([float(str(row["recall@10"])) for row in answerable]),
        "mrr": mean([float(str(row["mrr"])) for row in answerable]),
        "refusal_accuracy": refusal_accuracy(predicted, expected),
    }
    return RetrievalOut(metrics=metrics, rows=rows)
