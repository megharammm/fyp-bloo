import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bloo.api.routes import chat
from bloo.core.config import Config
from bloo.rag.retrieve import Prepared


async def test_stream_reports_retrieval_before_answer_without_exposing_text(monkeypatch):
    state = SimpleNamespace(cfg=Config(), student_only=True, pool=None, embedder=None)
    result = Prepared("No match", [], None, None, 0.0, 12)
    monkeypatch.setattr(chat, "prepare", AsyncMock(return_value=result))
    monkeypatch.setattr(chat, "_persist_exchange", AsyncMock(return_value=None))
    response = await chat._stream_chat(state, "question")
    events = [part async for part in response.body_iterator]
    assert [part.splitlines()[0] for part in events] == [
        "event: retrieved",
        "event: token",
        "event: citations",
        "event: done",
    ]
    assert json.loads(events[0].split("data: ")[1]) == {"count": 0, "ms": 12}


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Hi!", "Hi"),
        ("How are you?", "doing well"),
        ("How’s your day?", "doing well"),
        ("Hi, how do I register?", "exam registration"),
        ("Can you help me with registration?", "exam registration"),
        ("Tell me about registration.", "registration"),
        ("Thanks, Bloo!", "welcome"),
        ("How much is the fee?", "Which fee"),
    ],
)
async def test_conversation_replies_need_no_sources(monkeypatch, question, expected):
    state = SimpleNamespace(cfg=Config(), student_only=True, pool=None, embedder=None)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bloo=state)))
    monkeypatch.setattr(chat, "_persist_exchange", AsyncMock(return_value=None))
    for stream in (False, True):
        response = await chat.chat(request, chat.ChatRequest(question=question, stream=stream))
        if stream:
            events = [part async for part in response.body_iterator]
            data = {e.splitlines()[0]: json.loads(e.split("data: ")[1]) for e in events}
            assert expected in data["event: token"]["t"]
            assert data["event: citations"]["citations"] == []
            assert not data["event: done"]["refused"]
        else:
            assert expected in response["answer"]
            assert not response["refused"] and not response["citations"]


def test_greeting_with_real_question_still_retrieves_documents():
    assert chat.conversation_reply("Hi, when does the library open?") is None
    assert chat.conversation_reply("Hi, how much is the hostel fee?") is None
    assert chat.conversation_reply("What is the tuition fee?") is None


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Who is Elon Musk?", "campus questions"),
        ("When is the next cultural festival?", "festival"),
    ],
)
async def test_unsupported_turns(monkeypatch, question, expected):
    from bloo.rag import retrieve

    state = SimpleNamespace(
        cfg=Config(),
        student_only=True,
        pool=None,
        embedder=SimpleNamespace(embed_query=AsyncMock(return_value=[])),
    )
    monkeypatch.setattr(retrieve, "hybrid_search", AsyncMock(return_value=[]))
    monkeypatch.setattr(chat, "_persist_exchange", AsyncMock(return_value=None))
    monkeypatch.setattr(
        chat.LlmClient, "from_config", lambda cfg: SimpleNamespace(model=lambda: "test")
    )
    assert await chat._offline_answer(state, question) is None
    result = await chat._json_chat(state, question)
    assert result["refused"] and not result["citations"]
    assert expected in result["answer"] and "admin office" not in result["answer"]
    response = await chat._stream_chat(state, question)
    events = [json.loads(e.split("data: ")[1]) async for e in response.body_iterator]
    assert events[1]["t"] == result["answer"]
    assert not events[2]["citations"] and events[-1]["refused"]


@pytest.mark.parametrize(
    ("question", "text", "missing"),
    [
        ("Tell me a joke and when does the cafeteria open?", "Cafeteria hours", False),
        ("When is the next cultural festival?", "Holidays and winter break", True),
        ("When is the next cultural festival?", "Cultural Fest: 15 March", False),
        ("Tell me about festivals and when the library opens", "Library hours", False),
        (
            "When is the next cultural festival and when does the library open?",
            "Library hours",
            False,
        ),
    ],
)
async def test_campus_evidence(monkeypatch, question, text, missing):
    from bloo.rag import retrieve

    hits = [SimpleNamespace(similarity=0.75, text=text, title="Calendar")]
    monkeypatch.setattr(retrieve, "hybrid_search", AsyncMock(return_value=hits))
    route = SimpleNamespace(route="out_of_scope", confidence=0.99, topic=None)
    result = await retrieve.prepare(
        None,
        Config(),
        SimpleNamespace(embed_query=AsyncMock(return_value=[])),
        SimpleNamespace(route=AsyncMock(return_value=route)),
        question,
    )
    if missing:
        assert "festival dates" in result.refusal
    else:
        assert result.chunks == hits and result.refusal is None


async def test_generation_failure_without_cached_answer(monkeypatch):
    from bloo.rag import retrieve

    async def failed_stream(*args):
        raise RuntimeError("offline")
        yield ""

    state = SimpleNamespace(cfg=Config(), student_only=True, pool=None, embedder=None)
    question = "When is the campus robotics club meeting?"
    prepared = AsyncMock(return_value=Prepared(None, [], None, None, 0.8, 10))
    monkeypatch.setattr(chat, "prepare", prepared)
    monkeypatch.setattr(retrieve, "prepare", prepared)
    llm = SimpleNamespace(
        complete=AsyncMock(side_effect=RuntimeError("offline")), stream=failed_stream
    )
    monkeypatch.setattr(chat.LlmClient, "from_config", lambda cfg: llm)
    result = await chat._json_chat(state, question)
    assert result.status_code == 502
    response = await chat._stream_chat(state, question)
    events = [e.splitlines()[0] async for e in response.body_iterator]
    assert events == ["event: retrieved", "event: error"]
