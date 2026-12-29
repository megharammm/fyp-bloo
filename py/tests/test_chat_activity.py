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
    assert chat.conversation_reply("Hi, how much is the hostel fee?") is None
    assert chat.conversation_reply("What is the tuition fee?") is None
