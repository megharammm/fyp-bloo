from bloo.rag.llm import LlmClient


def test_stalled_llm_read_times_out_after_twenty_seconds():
    client = LlmClient("http://127.0.0.1:9/v1/chat/completions", "test-key", "test-model")
    assert client._client.timeout.read == 20.0


def test_body_carries_the_token_budget_and_thinking_switch():
    client = LlmClient(
        "http://127.0.0.1:9/v1/chat/completions",
        "test-key",
        "test-model",
        max_tokens=700,
        disable_thinking=True,
    )
    body = client._body("system", "user", False)
    assert body["max_tokens"] == 700
    assert body["chat_template_kwargs"] == {"thinking": False}
    assert body["stream"] is False


def test_body_omits_the_switch_by_default():
    client = LlmClient(
        "http://127.0.0.1:9/v1/chat/completions",
        "test-key",
        "test-model",
    )
    body = client._body("system", "user", True)
    assert "chat_template_kwargs" not in body
    assert body["max_tokens"] == 500
