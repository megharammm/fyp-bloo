from fastapi.testclient import TestClient


def test_shared_navigation_keeps_private_tools_local():
    from bloo.api.app import _templates

    templates = _templates()
    for page in ("chat", "admin", "thx01"):
        template = templates.get_template(page + ".html")
        local = template.render(suggestions=["Library?"])
        assert 'id="sidebar"' in local and 'id="theme"' in local
        assert 'href="/admin"' in local and 'href="/thx01"' in local
    public = templates.get_template("chat.html").render(student_only=True)
    assert 'href="/admin"' not in public and 'href="/thx01"' not in public
    assert 'id="history"' in public and '<textarea id="q"' in public


def test_public_app_exposes_chat_without_admin_or_local_database(monkeypatch):
    from bloo.api.public import app

    monkeypatch.delenv("BLOO_CHAT_URL", raising=False)
    with TestClient(app) as client:
        for path in ("/admin", "/api/admin/documents", "/thx01", "/openapi.json"):
            assert client.get(path).status_code == 404
        assert client.get("/health").status_code == 503
        assert client.post("/api/chat", json={"question": "fees"}).status_code == 503
        assert client.get("/static/app.css").status_code == 200
        for font in ("bricolage-grotesque", "jetbrains-mono", "inter"):
            assert client.get(f"/static/fonts/{font}.woff2").content.startswith(b"wOF2")
        assert client.get("/rag-explained.html").status_code == 200


def test_student_chat_limits_questions_and_hides_internal_errors():
    import pytest
    from bloo.api.routes.chat import ChatRequest, _detail
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ChatRequest(question="x" * 2001)
    assert "private" not in _detail(RuntimeError("private"), student_only=True)
