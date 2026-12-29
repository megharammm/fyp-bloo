"""End-to-end answering: route -> embed -> hybrid retrieve -> prompt -> generate -> cite."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field

import asyncpg

from bloo.core.config import Config
from bloo.rag.embed import Embedder
from bloo.rag.llm import LlmClient
from bloo.rag.prompt import (
    REDIRECT,
    REFUSAL,
    SYSTEM_PROMPT,
    campus_subject,
    unsupported_reply,
    user_prompt,
)
from bloo.rag.store import RetrievedChunk, hybrid_search
from bloo.rag.thx import ThxClient

MIN_SIMILARITY = 0.40
MAX_CITATIONS = 4

_APOSTROPHES = str.maketrans({"‘": "'", "’": "'", "ʼ": "'", "`": "'"})

_REFUSALS = (
    "couldn't find that in the campus documents",
    "could not find that in the campus documents",
    "couldn't find any information",
    "could not find any information",
    "not in the campus documents",
)


def is_refusal(text: str) -> bool:
    """True when the model declined to answer from the corpus.

    Models occasionally return a typographic apostrophe ("couldn’t") or
    expand the contraction, so compare a normalised form instead of the exact
    prompt string.
    """

    flat = " ".join(text.translate(_APOSTROPHES).lower().split())
    return (
        flat in {REFUSAL.lower(), REDIRECT.lower()}
        or flat.startswith(
            ("i couldn't verify", "i could not verify", "i focus on campus questions")
        )
        or any(phrase in flat for phrase in _REFUSALS)
    )


@dataclass(slots=True)
class Prepared:
    refusal: str | None
    chunks: list[RetrievedChunk]
    route: str | None
    topic: str | None
    best_similarity: float
    latency_ms: int


@dataclass(slots=True)
class AnswerOut:
    answer: str
    refused: bool
    citations: list[dict] = field(default_factory=list)
    retrieved: int = 0
    best_similarity: float = 0.0
    route: str | None = None
    topic: str | None = None
    latency_ms: int = 0
    model: str = ""


async def prepare(
    pool: asyncpg.Pool,
    cfg: Config,
    embedder: Embedder,
    thx: ThxClient,
    question: str,
) -> Prepared:
    started = time.perf_counter()
    question = question.strip()

    if not question:
        return Prepared(REFUSAL, [], None, None, 0.0, 0)

    async def retrieve() -> list[RetrievedChunk]:
        embedding = await embedder.embed_query(question)
        return await hybrid_search(pool, question, embedding, 40)

    route, hits = await asyncio.gather(thx.route(question), retrieve())

    route_name = route.route if route else None
    topic = route.topic if route else None

    best_similarity = max((hit.similarity for hit in hits), default=0.0)
    chunks = hits[: cfg.context_chunks]

    # Holiday calendars score highly for festivals even when no event is listed.
    subject = campus_subject(question)
    festival_only = re.fullmatch(
        r"(?:when is|what is the date of) (?:the )?(?:next )?(?:campus )?"
        r"(?:cultural )?fest(?:ival)?[?.! ]*",
        question.strip().casefold(),
    )
    missing_event = festival_only and not any(
        re.search(r"\bfest(?:ival)?s?\b", f"{chunk.title} {chunk.text}", re.I) for chunk in chunks
    )
    if not hits or best_similarity < MIN_SIMILARITY or missing_event:
        redirect = route and route.route == "out_of_scope" and route.confidence >= 0.8
        return Prepared(
            REDIRECT if redirect and not subject else unsupported_reply(question),
            chunks,
            route_name,
            topic,
            best_similarity,
            int((time.perf_counter() - started) * 1000),
        )

    return Prepared(
        None,
        chunks,
        route_name,
        topic,
        best_similarity,
        int((time.perf_counter() - started) * 1000),
    )


async def answer(
    pool: asyncpg.Pool,
    cfg: Config,
    embedder: Embedder,
    thx: ThxClient,
    llm: LlmClient,
    question: str,
    prepared: Prepared | None = None,
) -> AnswerOut:
    started = time.perf_counter()
    if prepared is None:
        prepared = await prepare(pool, cfg, embedder, thx, question)

    if prepared.refusal is not None:
        return AnswerOut(
            answer=prepared.refusal,
            refused=True,
            citations=[],
            retrieved=len(prepared.chunks),
            best_similarity=prepared.best_similarity,
            route=prepared.route,
            topic=prepared.topic,
            latency_ms=int((time.perf_counter() - started) * 1000),
            model=llm.model(),
        )

    user = user_prompt(question, prepared.chunks)
    answer_text = await llm.complete(SYSTEM_PROMPT, user)
    refused = is_refusal(answer_text)

    indices = citation_indices(answer_text, len(prepared.chunks))

    citations: list[dict] = []
    if not refused:
        for position, index in enumerate(indices):
            chunk = prepared.chunks[index]
            if position == 0 and cfg.thx_citations:
                quote = await thx.excerpt(chunk_body(chunk.text), question)
                if not quote or quote not in chunk.text:
                    quote = pick_quote(chunk.text, question)
            else:
                quote = pick_quote(chunk.text, question)
            if not quote.strip():
                continue
            citations.append(citation_for(chunk, quote))

    return AnswerOut(
        answer=answer_text,
        refused=refused,
        citations=citations,
        retrieved=len(prepared.chunks),
        best_similarity=prepared.best_similarity,
        route=prepared.route,
        topic=prepared.topic,
        latency_ms=int((time.perf_counter() - started) * 1000),
        model=llm.model(),
    )


def citation_indices(answer: str, count: int) -> list[int]:
    indices = used_indices(answer)
    if not indices and not answer.rstrip().endswith("?"):
        return list(range(min(count, 2)))
    return [index for index in indices if index < count][:MAX_CITATIONS]


def used_indices(answer: str) -> list[int]:
    out: list[int] = []
    i = 0
    while i < len(answer):
        if answer[i] == "[":
            j = i + 1
            number = 0
            digits = 0
            while j < len(answer) and answer[j].isdigit():
                number = number * 10 + int(answer[j])
                j += 1
                digits += 1
            if digits > 0 and j < len(answer) and answer[j] == "]" and number > 0:
                index = number - 1
                if index not in out:
                    out.append(index)
                i = j
        i += 1
    return out


def citation_for(chunk: RetrievedChunk, quote: str) -> dict:
    return {
        "title": chunk.title,
        "section_path": chunk.section_path,
        "kind": chunk.kind,
        "url": chunk.canonical_url if chunk.kind == "html" else None,
        "page_label": f"p. {chunk.page_from}" if chunk.page_from is not None else None,
        "quote": quote,
        "score": chunk.similarity,
    }


def chunk_body(text: str) -> str:
    head, separator, body = text.partition("\n\n")
    if separator and " > " in head and body.strip():
        return body
    return text


def pick_quote(text: str, question: str) -> str:
    text = chunk_body(text)
    terms: list[str] = []
    for word in question.split():
        start, end = 0, len(word)
        while start < end and not word[start].isalnum():
            start += 1
        while end > start and not word[end - 1].isalnum():
            end -= 1
        term = word[start:end].lower()
        if len(term) > 2:
            terms.append(term)

    best = ""
    best_score = 0
    for sentence in _sentences(text):
        candidate = sentence.strip()
        if len(candidate) < 20:
            continue
        lower = candidate.lower()
        score = sum(1 for term in terms if term in lower)
        if score > best_score:
            best_score = score
            best = candidate

    if not best:
        best = text[:240]
    if len(best) > 320:
        best = best[:320]
    return best


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    buf = ""
    for index, char in enumerate(text):
        buf += char
        if char in ".!?":
            nxt = text[index + 1] if index + 1 < len(text) else ""
            boundary = nxt == "" or nxt.isspace()
        elif char == "\n":
            boundary = True
        else:
            boundary = False
        if boundary:
            out.append(buf)
            buf = ""
    if buf.strip():
        out.append(buf)
    return out
