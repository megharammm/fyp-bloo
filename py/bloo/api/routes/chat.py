"""Chat page, search, chat (JSON + SSE) and feedback."""

from __future__ import annotations

import json
import time
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from bloo.api.state import AppState
from bloo.rag.llm import LlmClient
from bloo.rag.offline import OFFLINE_MODEL, CachedAnswer
from bloo.rag.offline import enabled as offline_enabled
from bloo.rag.offline import lookup as cached_answer
from bloo.rag.prompt import SYSTEM_PROMPT, conversation_reply, user_prompt
from bloo.rag.retrieve import (
    answer,
    citation_for,
    citation_indices,
    is_refusal,
    pick_quote,
    prepare,
)
from bloo.rag.store import hybrid_search
from bloo.rag.thx import ThxClient

router = APIRouter()

DEFAULT_SUGGESTIONS = [
    "What is the hostel fee per semester?",
    "How many books can an undergraduate borrow?",
    "When does the revaluation window open?",
    "Which bus route goes to the north campus?",
    "What are the mess timings?",
]


class ChatRequest(BaseModel):
    question: str = Field(max_length=2000)
    stream: bool = False


class FeedbackRequest(BaseModel):
    message_id: UUID
    verdict: int
    note: str | None = Field(None, max_length=2000)


def _detail(error: Exception, student_only: bool) -> str:
    if student_only:
        return "Bloo could not complete this request. Please try again shortly."
    return str(error)


def _state(request: Request) -> AppState:
    return request.app.state.bloo


def _error(status: int, message: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message, **extra})


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


@router.get("/")
async def chat_page(request: Request):
    state = _state(request)
    suggestions = DEFAULT_SUGGESTIONS
    try:
        raw = await state.pool.fetchval(
            "select value from app_settings where key = 'suggested_questions'"
        )
        if raw is not None:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(parsed, list):
                items = [str(item) for item in parsed if isinstance(item, str)][:5]
                if items:
                    suggestions = items
    except Exception:
        pass

    template = state.templates.get_template("chat.html")
    return HTMLResponse(
        content=template.render(version="0.1.0", suggestions=suggestions)
    )


@router.get("/api/search")
async def search(request: Request, q: str = ""):
    state = _state(request)
    if not q.strip():
        return _error(400, "q is required")

    try:
        embedding = await state.embedder.embed_query(q)
    except Exception as error:
        return _error(500, _detail(error, state.student_only))

    try:
        hits = await hybrid_search(state.pool, q, embedding, 10)
    except Exception as error:
        return _error(500, _detail(error, state.student_only))

    return {
        "query": q,
        "hits": [
            {
                "id": hit.id,
                "document_id": hit.document_id,
                "title": hit.title,
                "section_path": hit.section_path,
                "page": hit.page_from,
                "rrf": hit.rrf,
                "similarity": hit.similarity,
                "text": hit.text[:240],
            }
            for hit in hits
        ],
    }


async def _persist_exchange(
    state: AppState,
    question: str,
    answer_text: str,
    citations: list[dict],
    route: str | None,
    latency_ms: int,
    model: str,
) -> UUID | None:
    try:
        conversation = await state.pool.fetchval(
            "insert into conversations (title) values ($1) returning id",
            question[:80],
        )
        await state.pool.execute(
            "insert into messages (conversation_id, role, content) values ($1, 'user', $2)",
            conversation,
            question,
        )
        message = await state.pool.fetchval(
            """
            insert into messages (conversation_id, role, content, route, latency_ms, model)
            values ($1, 'assistant', $2, $3, $4, $5) returning id
            """,
            conversation,
            answer_text,
            route,
            latency_ms,
            model,
        )
        for ordinal, citation in enumerate(citations):
            await state.pool.execute(
                """
                insert into citations
                    (message_id, title, section_path, kind, url, page_label, quote, score, ord)
                values ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                """,
                message,
                citation["title"],
                citation["section_path"],
                citation["kind"],
                citation["url"],
                citation["page_label"],
                citation["quote"],
                citation["score"],
                ordinal,
            )
        return message
    except Exception:
        return None


async def _offline_answer(
    state: AppState, question: str
) -> CachedAnswer | None:
    """Return a cached answer only when the demo toggle is on."""

    cached = cached_answer(question)
    if cached is None or not await offline_enabled(state.pool):
        return None
    return cached


async def _offline_json(state: AppState, question: str, error: Exception) -> dict | None:
    cached = await _offline_answer(state, question)
    if cached is None:
        return None

    started = time.perf_counter()
    message_id = await _persist_exchange(
        state,
        question,
        cached.answer,
        list(cached.citations),
        "offline",
        int((time.perf_counter() - started) * 1000),
        OFFLINE_MODEL,
    )
    return {
        "answer": cached.answer,
        "refused": False,
        "citations": list(cached.citations),
        "message_id": message_id,
        "meta": {
            "route": "offline",
            "topic": None,
            "retrieved": len(cached.citations),
            "best_similarity": 0.0,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "model": OFFLINE_MODEL,
            "offline": True,
            "reason": _detail(error, state.student_only)[:200],
        },
    }


async def _offline_events(
    state: AppState, question: str, error: Exception, started: float
) -> list[str] | None:
    cached = await _offline_answer(state, question)
    if cached is None:
        return None

    message_id = await _persist_exchange(
        state,
        question,
        cached.answer,
        list(cached.citations),
        "offline",
        int((time.perf_counter() - started) * 1000),
        OFFLINE_MODEL,
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    return [
        _sse("token", {"t": cached.answer}),
        _sse("citations", {"citations": list(cached.citations)}),
        _sse(
            "done",
            {
                "latency_ms": latency_ms,
                "first_token_ms": latency_ms,
                "refused": False,
                "message_id": str(message_id) if message_id else None,
                "offline": True,
                "model": OFFLINE_MODEL,
                "reason": _detail(error, state.student_only)[:200],
            },
        ),
    ]


@router.post("/api/chat")
async def chat(request: Request, body: ChatRequest):
    state = _state(request)
    if not body.question.strip():
        return _error(400, "question is required")

    reply = conversation_reply(body.question)
    if reply:
        started = time.perf_counter()
        message_id = await _persist_exchange(
            state, body.question, reply, [], "conversation", 0, "local"
        )
        ms = int((time.perf_counter() - started) * 1000)
        if body.stream:
            return StreamingResponse(
                iter(
                    [
                        _sse("token", {"t": reply}),
                        _sse("citations", {"citations": []}),
                        _sse(
                            "done",
                            {
                                "refused": False,
                                "latency_ms": ms,
                                "message_id": str(message_id) if message_id else None,
                            },
                        ),
                    ]
                ),
                media_type="text/event-stream",
            )
        return {
            "answer": reply,
            "citations": [],
            "refused": False,
            "message_id": message_id,
            "meta": {
                "route": "conversation",
                "model": "local",
                "latency_ms": ms,
                "topic": None,
                "retrieved": 0,
                "best_similarity": 0.0,
                "offline": False,
            },
        }

    if body.stream:
        return await _stream_chat(state, body.question)
    return await _json_chat(state, body.question)


async def _json_chat(state: AppState, question: str):
    try:
        llm = LlmClient.from_config(state.cfg)
    except Exception as error:
        offline = await _offline_json(state, question, error)
        return offline if offline is not None else _error(503, _detail(error, state.student_only))

    thx = ThxClient(state.cfg, enabled=not state.student_only)
    try:
        out = await answer(state.pool, state.cfg, state.embedder, thx, llm, question)
    except Exception as error:
        offline = await _offline_json(state, question, error)
        return offline if offline is not None else _error(502, _detail(error, state.student_only))

    message_id = await _persist_exchange(
        state,
        question,
        out.answer,
        out.citations,
        out.route,
        out.latency_ms,
        out.model,
    )

    return {
        "answer": out.answer,
        "refused": out.refused,
        "citations": out.citations,
        "message_id": message_id,
        "meta": {
            "route": out.route,
            "topic": out.topic,
            "retrieved": out.retrieved,
            "best_similarity": out.best_similarity,
            "latency_ms": out.latency_ms,
            "model": out.model,
            "offline": False,
        },
    }


async def _stream_chat(state: AppState, question: str):
    async def events():
        started = time.perf_counter()
        thx = ThxClient(state.cfg, enabled=not state.student_only)

        try:
            prepared = await prepare(state.pool, state.cfg, state.embedder, thx, question)
        except Exception as error:
            yield _sse("error", {"error": _detail(error, state.student_only)})
            return

        yield _sse("retrieved", {"count": len(prepared.chunks), "ms": prepared.latency_ms})
        if prepared.refusal is not None:
            message_id = await _persist_exchange(
                state,
                question,
                prepared.refusal,
                [],
                None,
                int((time.perf_counter() - started) * 1000),
                "refusal",
            )
            yield _sse("token", {"t": prepared.refusal})
            yield _sse("citations", {"citations": []})
            yield _sse(
                "done",
                {
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                    "refused": True,
                    "message_id": str(message_id) if message_id else None,
                },
            )
            return

        try:
            llm = LlmClient.from_config(state.cfg)
        except Exception as error:
            fallback = await _offline_events(state, question, error, started)
            if fallback is None:
                yield _sse("error", {"error": _detail(error, state.student_only)})
                return
            for event in fallback:
                yield event
            return

        user = user_prompt(question, prepared.chunks)
        full = ""
        first_token_ms: int | None = None

        try:
            async for token in llm.stream(SYSTEM_PROMPT, user):
                if first_token_ms is None:
                    first_token_ms = int((time.perf_counter() - started) * 1000)
                full += token
                yield _sse("token", {"t": token})
        except Exception as error:
            fallback = await _offline_events(state, question, error, started)
            if fallback is None:
                yield _sse("error", {"error": _detail(error, state.student_only)})
                return
            for event in fallback:
                yield event
            return

        if not full.strip():
            error = RuntimeError("LLM returned an empty answer")
            fallback = await _offline_events(state, question, error, started)
            if fallback is None:
                yield _sse("error", {"error": _detail(error, state.student_only)})
                return
            for event in fallback:
                yield event
            return

        refused = is_refusal(full)
        citations: list[dict] = []
        if not refused:
            indices = citation_indices(full, len(prepared.chunks))
            citations = [
                citation_for(
                    prepared.chunks[index],
                    pick_quote(prepared.chunks[index].text, question),
                )
                for index in indices
            ]
        yield _sse("citations", {"citations": citations})

        message_id = await _persist_exchange(
            state,
            question,
            full,
            citations,
            prepared.route,
            int((time.perf_counter() - started) * 1000),
            llm.model(),
        )
        yield _sse(
            "done",
            {
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "first_token_ms": first_token_ms,
                "refused": refused,
                "message_id": str(message_id) if message_id else None,
            },
        )

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/feedback")
async def feedback(request: Request, body: FeedbackRequest):
    state = _state(request)
    if body.verdict not in (1, -1):
        return _error(400, "verdict must be 1 or -1")

    try:
        await state.pool.execute(
            "insert into feedback (message_id, verdict, note) values ($1, $2, $3)",
            body.message_id,
            body.verdict,
            body.note,
        )
    except Exception as error:
        return _error(500, _detail(error, state.student_only))
    return {"ok": True}
