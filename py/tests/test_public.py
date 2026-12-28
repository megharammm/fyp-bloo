from fastapi.testclient import TestClient


def test_public_app_exposes_chat_without_admin_or_local_database(monkeypatch):
    from bloo.api.public import app

    monkeypatch.delenv("BLOO_CHAT_URL", raising=False)
    with TestClient(app) as client:
        for path in ("/admin", "/api/admin/documents", "/thx01", "/openapi.json"):
            assert client.get(path).status_code == 404
        assert client.get("/health").status_code == 503
        assert client.post("/api/chat", json={"question": "fees"}).status_code == 503
        assert client.get("/static/app.css").status_code == 200
        assert client.get("/rag-explained.html").status_code == 200


def test_student_chat_limits_questions_and_hides_internal_errors():
    import pytest
    from bloo.api.routes.chat import ChatRequest, _detail
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ChatRequest(question="x" * 2001)
    assert "private" not in _detail(RuntimeError("private"), student_only=True)
