import pytest
from bloo.core.config import Config


def test_decider_follows_the_halx_key():
    assert Config(_env_file=None, HALX_API_KEY="k").decider == "thx-01"
    assert Config(_env_file=None, HALX_API_KEY="").decider == "local"
    assert Config(_env_file=None, HALX_API_KEY="k", BLOO_DECIDER="local").decider == "local"
    assert Config(_env_file=None, HALX_API_KEY="", BLOO_DECIDER="thx").decider == "thx-01"


def test_chat_url_is_normalised():
    base = Config(_env_file=None, LLM_BASE_URL="https://api.example/v1/")
    assert base.chat_url == "https://api.example/v1/chat/completions"
    done = Config(_env_file=None, LLM_BASE_URL="https://api.example/v1/chat/completions")
    assert done.chat_url == "https://api.example/v1/chat/completions"


def test_flags_accept_1_and_true():
    assert Config(_env_file=None, BLOO_AUTO_MIGRATE="1").auto_migrate is True
    assert Config(_env_file=None, BLOO_AUTO_MIGRATE="true").auto_migrate is True
    assert Config(_env_file=None, BLOO_AUTO_MIGRATE="0").auto_migrate is False
    assert Config(_env_file=None, BLOO_THX_CITATIONS="0").thx_citations is False


def test_llm_token_budget_and_thinking_flag():
    cfg = Config(_env_file=None, LLM_MAX_TOKENS="1200", LLM_DISABLE_THINKING="1")
    assert cfg.llm_max_tokens == 1200
    assert cfg.llm_disable_thinking is True
    assert Config(_env_file=None, LLM_DISABLE_THINKING="0").llm_disable_thinking is False
    assert Config(_env_file=None, LLM_DISABLE_THINKING="true").llm_disable_thinking is True
    assert Config(_env_file=None).llm_max_tokens == 500


def test_missing_keys_raise_with_a_clear_message():
    cfg = Config(_env_file=None, LLM_API_KEY="", HALX_API_KEY="")
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        cfg.require_llm()
    with pytest.raises(RuntimeError, match="HALX_API_KEY"):
        cfg.require_halx()


def test_defaults_match_the_documented_config():
    cfg = Config(_env_file=None, HALX_API_KEY="", LLM_API_KEY="")
    assert cfg.bind == "127.0.0.1:27810"
    assert cfg.embed_model == "BAAI/bge-small-en-v1.5"
    assert cfg.embed_dim == 384
    assert cfg.context_chunks == 4
