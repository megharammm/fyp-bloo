"""Runtime configuration.

Reads every setting from the environment (or `.env`) so the API, the worker and
the tests share one configuration object.
"""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

load_dotenv()


def _flag(value: str | None, default: str = "0") -> bool:
    return (value or default).strip() == "1"


class Config(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    bind: str = Field("127.0.0.1:27810", validation_alias="BLOO_BIND")
    database_url: str = Field(
        "postgres://bloo:bloo_local@127.0.0.1:27432/blooai",
        validation_alias="DATABASE_URL",
    )
    data_dir: Path = Field(Path("./data"), validation_alias="BLOO_DATA_DIR")
    content_dir: Path = Field(Path("./content"), validation_alias="BLOO_CONTENT_DIR")
    auto_migrate_raw: str = Field("1", validation_alias="BLOO_AUTO_MIGRATE")

    halx_base_url: str = Field("https://api.hal-x.ai", validation_alias="HALX_BASE_URL")
    halx_api_key: str | None = Field(None, validation_alias="HALX_API_KEY")

    llm_base_url: str = Field("https://api.openai.com/v1", validation_alias="LLM_BASE_URL")
    llm_api_key: str | None = Field(None, validation_alias="LLM_API_KEY")
    llm_model: str = Field("gpt-4o-mini", validation_alias="LLM_MODEL")
    llm_max_tokens: int = Field(500, validation_alias="LLM_MAX_TOKENS")
    llm_disable_thinking_raw: str = Field("0", validation_alias="LLM_DISABLE_THINKING")

    embed_model: str = Field(
        "BAAI/bge-small-en-v1.5", validation_alias="BLOO_EMBED_MODEL"
    )
    embed_dim: int = Field(384, validation_alias="BLOO_EMBED_DIM")
    embed_provider: str = Field("local", validation_alias="BLOO_EMBED_PROVIDER")
    embed_base_url: str = Field(
        "https://api.jina.ai/v1", validation_alias="BLOO_EMBED_BASE_URL"
    )
    embed_api_key: str | None = Field(None, validation_alias="BLOO_EMBED_API_KEY")

    decider_mode: str = Field("auto", validation_alias="BLOO_DECIDER")
    thx_citations_raw: str = Field("0", validation_alias="BLOO_THX_CITATIONS")
    context_chunks: int = Field(4, validation_alias="CONTEXT_CHUNKS")

    @property
    def auto_migrate(self) -> bool:
        return self.auto_migrate_raw.strip() in ("1", "true", "True", "yes")

    @property
    def thx_citations(self) -> bool:
        return self.thx_citations_raw.strip() in ("1", "true", "True", "yes")

    @property
    def llm_disable_thinking(self) -> bool:
        return self.llm_disable_thinking_raw.strip() in ("1", "true", "True", "yes")

    @property
    def decider(self) -> str:
        has_key = bool((self.halx_api_key or "").strip())
        if self.decider_mode == "thx":
            return "thx-01"
        if self.decider_mode in ("local", "off"):
            return "local"
        return "thx-01" if has_key else "local"

    @property
    def chat_url(self) -> str:
        base = self.llm_base_url.strip().rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def require_llm(self) -> str:
        key = (self.llm_api_key or "").strip()
        if not key:
            raise RuntimeError("LLM_API_KEY is not set (see .env.example)")
        return key

    def require_halx(self) -> str:
        key = (self.halx_api_key or "").strip()
        if not key:
            raise RuntimeError("HALX_API_KEY is not set (see .env.example)")
        return key


def load_config() -> Config:
    """Build the runtime config from the environment and `.env`.

    Pyright cannot see that pydantic-settings fills every field from the
    environment, so the constructor call is the one place that needs an ignore.
    """

    return Config()  # pyright: ignore[reportCallIssue]



