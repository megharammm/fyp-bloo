"""Generation suite: faithfulness, answer relevance, citation precision.

The answer is produced by the real pipeline, so this suite needs a working
chat LLM. Faithfulness uses THX-01 `noul`; pass `use_thx=False` to skip it
when the sidecar is unavailable.
"""

from __future__ import annotations

import asyncpg

from bloo.core.config import Config
from bloo.eval.golden import GoldenQuestion
from bloo.eval.metrics import citation_precision, cosine, mean, refusal_accuracy
from bloo.rag.embed import Embedder
from bloo.rag.llm import LlmClient
from bloo.rag.retrieve import answer, prepare
from bloo.rag.thx import ThxClient


async def run_generation(
    pool: asyncpg.Pool,
    cfg: Config,
    embedder: Embedder,
    thx: ThxClient,
    llm: LlmClient,
    questions: list[GoldenQuestion],
    use_thx: bool = True,
    limit: int | None = None,
) -> tuple[dict[str, float | None], list[dict[str, object]]]:
    selected = questions[:limit] if limit else questions
    rows: list[dict[str, object]] = []
    predicted: list[bool] = []
    expected: list[bool] = []
    faithfulness: list[float] = []
    relevance: list[float] = []
    precision: list[float] = []

    for question in selected:
        prepared = await prepare(pool, cfg, embedder, thx, question.question)
        refused = prepared.refusal is not None
        predicted.append(refused)
        expected.append(question.should_refuse)

        row: dict[str, object] = {
            "id": question.id,
            "question": question.question,
            "category": question.category,
            "should_refuse": question.should_refuse,
            "refused": refused,
            "answer": "",
            "citations": 0,
            "faithfulness": None,
            "answer_relevance": None,
            "citation_precision": None,
        }

        if refused:
            rows.append(row)
            continue

        out = await answer(pool, cfg, embedder, thx, llm, question.question, prepared=prepared)
        row["answer"] = out.answer
        row["citations"] = len(out.citations)
        if out.refused:
            predicted[-1] = True
            rows.append(row)
            continue
        if question.should_refuse:
            # The pipeline answered an out-of-corpus question. refusal_accuracy
            # already records the miss; scoring the invented content would reward it.
            rows.append(row)
            continue

        context = "\n\n".join(chunk.text for chunk in prepared.chunks)
        if use_thx:
            supported = await thx.noul(context, out.answer)
            row["faithfulness"] = supported
            if supported is not None:
                faithfulness.append(supported)

        vectors = await embedder.embed_documents([question.question, out.answer])
        if len(vectors) == 2:
            score = cosine(vectors[0], vectors[1])
            row["answer_relevance"] = round(score, 4)
            relevance.append(score)

        chunk_texts: dict[tuple[str, str], list[str]] = {}
        for chunk in prepared.chunks:
            key = (chunk.title, chunk.section_path)
            chunk_texts.setdefault(key, []).append(chunk.text)
        precise = citation_precision(out.citations, chunk_texts)
        row["citation_precision"] = round(precise, 4)
        precision.append(precise)
        rows.append(row)

    metrics: dict[str, float | None] = {
        "refusal_accuracy": refusal_accuracy(predicted, expected),
        "faithfulness": mean(faithfulness) if faithfulness else None,
        "answer_relevance": mean(relevance) if relevance else None,
        "citation_precision": mean(precision) if precision else None,
    }
    return metrics, rows
