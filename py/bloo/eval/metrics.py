"""Pure metric functions.

Everything here is deterministic and DB-free so it can be unit-tested and
reused by both suites. Retrieval ranks are document ids, one entry per
document, best rank first.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence


def hit_at_k(ranked: Sequence[str], relevant: set[str], k: int = 5) -> float:
    """1.0 when a relevant document appears in the first k ranks."""
    if not relevant:
        return 0.0
    return 1.0 if any(doc in relevant for doc in ranked[:k]) else 0.0


def recall_at_k(ranked: Sequence[str], relevant: set[str], k: int = 10) -> float:
    """Fraction of the relevant documents found in the first k ranks."""
    if not relevant:
        return 0.0
    found = len(set(ranked[:k]) & relevant)
    return found / len(relevant)


def reciprocal_rank(ranked: Sequence[str], relevant: set[str]) -> float:
    """1 / rank of the first relevant document, or 0 when none is ranked."""
    for position, doc in enumerate(ranked, start=1):
        if doc in relevant:
            return 1.0 / position
    return 0.0


def refusal_accuracy(predicted: Sequence[bool], expected: Sequence[bool]) -> float:
    """Fraction of questions whose refusal decision matches the golden label."""
    if len(predicted) != len(expected):
        raise ValueError("predicted and expected refusal lists differ in length")
    if not predicted:
        return 0.0
    correct = sum(1 for p, e in zip(predicted, expected, strict=True) if p == e)
    return correct / len(predicted)


def cosine(left: Sequence[float], right: Sequence[float]) -> float:
    """Cosine similarity; 0.0 for a zero vector."""
    if len(left) != len(right):
        raise ValueError("vectors differ in length")
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / (left_norm * right_norm)


def citation_precision(
    citations: Sequence[Mapping[str, object]],
    chunk_texts: Mapping[tuple[str, str], Sequence[str]],
) -> float:
    """Fraction of citation quotes that appear verbatim in a cited chunk.

    A citation without a matching chunk or quote counts as imprecise, and an
    answer with no citations scores 0.0: an uncited answer is not evidence.
    """
    if not citations:
        return 0.0
    precise = 0
    for citation in citations:
        title = str(citation.get("title") or "")
        section = str(citation.get("section_path") or "")
        quote = str(citation.get("quote") or "")
        if not quote:
            continue
        texts = chunk_texts.get((title, section), ())
        if any(quote in text for text in texts):
            precise += 1
    return precise / len(citations)


def mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return sum(values) / len(values)
