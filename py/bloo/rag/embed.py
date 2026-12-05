"""Embedding providers.

Default is local ONNX `BAAI/bge-small-en-v1.5` (384 dimensions), the same model
and ONNX file as the Rust implementation. The remote OpenAI-compatible backend
stays dormant behind `BLOO_EMBED_PROVIDER=openai`.
"""

from __future__ import annotations

import asyncio
import json
import math
import threading
from pathlib import Path

import httpx

from bloo.core.config import Config

Embedding = list[float]


class Embedder:
    def dim(self) -> int:  # pragma: no cover - interface
        raise NotImplementedError

    def name(self) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    async def embed_documents(self, texts: list[str]) -> list[Embedding]:  # pragma: no cover
        raise NotImplementedError

    async def embed_query(self, text: str) -> Embedding:
        vectors = await self.embed_documents([text])
        if not vectors:
            raise RuntimeError("embedder returned no vector")
        return vectors[0]


class MockEmbedder(Embedder):
    """Deterministic, dependency-free embedder for tests and offline plumbing."""

    def __init__(self, dim: int = 384) -> None:
        self._dim = dim

    def dim(self) -> int:
        return self._dim

    def name(self) -> str:
        return "mock"

    async def embed_documents(self, texts: list[str]) -> list[Embedding]:
        return [_hash_vector(text, self._dim) for text in texts]


def _hash_vector(text: str, dim: int) -> Embedding:
    out: list[float] = []
    h = 0xCBF29CE484222325
    for byte in text.encode("utf-8"):
        h ^= byte
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    for i in range(dim):
        h ^= i
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        out.append(((h >> 40) / 16_777_216.0) - 0.5)
    norm = max(math.sqrt(sum(x * x for x in out)), 1e-6)
    return [x / norm for x in out]


class LocalEmbedder(Embedder):
    """`BAAI/bge-small-en-v1.5` through fastembed (ONNX, CPU only)."""

    def __init__(self, cache_dir: Path, model_name: str = "BAAI/bge-small-en-v1.5") -> None:
        from fastembed import TextEmbedding

        cache_dir.mkdir(parents=True, exist_ok=True)
        self._model = TextEmbedding(model_name=model_name, cache_dir=str(cache_dir))
        self._model_name = model_name
        self._lock = threading.Lock()
        self._dim = 384

    def dim(self) -> int:
        return self._dim

    def name(self) -> str:
        return "local-onnx"

    async def embed_documents(self, texts: list[str]) -> list[Embedding]:
        if not texts:
            return []

        def run() -> list[Embedding]:
            with self._lock:
                vectors = list(self._model.embed(texts, batch_size=64))
            out = [[float(value) for value in vector] for vector in vectors]
            for vector in out:
                if len(vector) != self._dim:
                    raise RuntimeError(
                        f"local embedder returned {len(vector)} dimensions, expected {self._dim}"
                    )
            return out

        return await asyncio.to_thread(run)


class OpenAiCompatEmbedder(Embedder):
    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        model: str,
        dim: int,
    ) -> None:
        base = base_url.strip().rstrip("/")
        if not base:
            raise ValueError("BLOO_EMBED_BASE_URL is empty")
        self._url = base if base.endswith("/embeddings") else f"{base}/embeddings"
        self._key = (api_key or "").strip() or None
        self._model = model
        self._dim = dim
        self._batch = 64
        self._client = httpx.AsyncClient(timeout=60.0)

    def dim(self) -> int:
        return self._dim

    def name(self) -> str:
        return "openai-compatible"

    async def embed_documents(self, texts: list[str]) -> list[Embedding]:
        out: list[Embedding] = []
        for start in range(0, len(texts), self._batch):
            chunk = texts[start : start + self._batch]
            headers = {"User-Agent": "BlooAI/0.1.0"}
            if self._key:
                headers["Authorization"] = f"Bearer {self._key}"
            response = await self._client.post(
                self._url,
                headers=headers,
                json={"model": self._model, "input": chunk, "dimensions": self._dim},
            )
            if response.status_code >= 400:
                raise RuntimeError(
                    f"embedding provider returned HTTP {response.status_code}: "
                    f"{response.text[:400]}"
                )
            out.extend(parse_embeddings(response.text, self._dim))
        return out


def parse_embeddings(body: str, expected_dim: int) -> list[Embedding]:
    parsed = json.loads(body)
    data = parsed.get("data") or []
    if not data:
        raise RuntimeError("embedding provider returned no vectors")
    data.sort(key=lambda item: item.get("index", 0))
    out: list[Embedding] = []
    for item in data:
        vector = item.get("embedding") or []
        if len(vector) != expected_dim:
            raise RuntimeError(
                "embedding dimension mismatch: provider returned "
                f"{len(vector)}, schema expects {expected_dim}"
            )
        out.append([float(value) for value in vector])
    return out


def build(cfg: Config) -> Embedder:
    provider = (cfg.embed_provider or "local").lower()
    if provider == "mock":
        return MockEmbedder(cfg.embed_dim)
    if provider in ("openai", "api"):
        if not (cfg.embed_api_key or "").strip():
            raise RuntimeError(
                "BLOO_EMBED_PROVIDER=openai needs BLOO_EMBED_API_KEY "
                "(Jina/Mistral/OpenAI). Leave the provider at `local` to avoid this."
            )
        return OpenAiCompatEmbedder(
            cfg.embed_base_url, cfg.embed_api_key, cfg.embed_model, cfg.embed_dim
        )
    if provider in ("local", ""):
        embedder = LocalEmbedder(cfg.data_dir / "models", cfg.embed_model)
        if embedder.dim() != cfg.embed_dim:
            raise RuntimeError(
                f"BLOO_EMBED_DIM={cfg.embed_dim} but bge-small produces {embedder.dim()} dims"
            )
        return embedder
    raise RuntimeError(
        f"unknown BLOO_EMBED_PROVIDER {cfg.embed_provider!r}; "
        "expected `local`, `openai` or `mock`"
    )
