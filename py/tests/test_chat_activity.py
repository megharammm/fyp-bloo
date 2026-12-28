import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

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
        "event: retrieved", "event: token", "event: citations", "event: done"
    ]
    assert json.loads(events[0].split("data: ")[1]) == {"count": 0, "ms": 12}
