"""Golden-set loader.

The YAML file is user data: the harness only reads it. Documents are named by
title (for the seed corpus, the file name such as `fees.md`); UUIDs from an
older golden file are accepted and resolved by the retrieval suite.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True, slots=True)
class GoldenQuestion:
    id: str
    question: str
    gold_answer: str
    gold_docs: tuple[str, ...]
    should_refuse: bool
    category: str


def load_golden(path: Path) -> list[GoldenQuestion]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"{path}: expected a non-empty YAML list")

    out: list[GoldenQuestion] = []
    seen: set[str] = set()
    for index, row in enumerate(raw, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"{path}: row {index} is not a mapping")
        question_id = str(row.get("id") or "").strip()
        question = str(row.get("question") or "").strip()
        if not question_id or not question:
            raise ValueError(f"{path}: row {index} needs id and question")
        if question_id in seen:
            raise ValueError(f"{path}: duplicate id {question_id!r}")
        seen.add(question_id)

        docs = row.get("gold_docs", row.get("gold_doc_ids", row.get("gold_doc_id"))) or []
        if isinstance(docs, str):
            docs = [docs]
        if not isinstance(docs, list):
            raise ValueError(f"{path}: {question_id}: gold_docs must be a list")
        gold_docs = tuple(str(doc).strip() for doc in docs if str(doc).strip())

        should_refuse = bool(row.get("should_refuse", False))
        if not should_refuse and not gold_docs:
            raise ValueError(f"{path}: {question_id}: answerable rows need gold_docs")

        out.append(
            GoldenQuestion(
                id=question_id,
                question=question,
                gold_answer=str(row.get("gold_answer") or "").strip(),
                gold_docs=gold_docs,
                should_refuse=should_refuse,
                category=str(row.get("category") or "general").strip() or "general",
            )
        )
    return out


def as_dict(question: GoldenQuestion) -> dict[str, Any]:
    return {
        "id": question.id,
        "question": question.question,
        "gold_answer": question.gold_answer,
        "gold_docs": list(question.gold_docs),
        "should_refuse": question.should_refuse,
        "category": question.category,
    }
