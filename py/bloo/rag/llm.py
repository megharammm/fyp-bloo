"""Chat completions client (OpenAI-compatible), streaming and non-streaming."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from bloo.core.config import Config


class LlmClient:
    def __init__(self, url: str, key: str, model: str) -> None:
        self._url = url
        self._key = key
        self._model = model
        self._client = httpx.AsyncClient(
            timeout=180.0,
            headers={"User-Agent": "BlooAI/0.1.0"},
        )

    @classmethod
    def from_config(cls, cfg: Config) -> LlmClient:
        return cls(cfg.chat_url, cfg.require_llm(), cfg.llm_model)

    def model(self) -> str:
        return self._model

    def _body(self, system: str, user: str, stream: bool) -> dict:
        return {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.1,
            "max_tokens": 500,
            "stream": stream,
        }

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._key}",
            "x-opencode-session": "bloo-chat",
        }

    async def complete(self, system: str, user: str) -> str:
        response = await self._client.post(
            self._url,
            headers=self._headers(),
            json=self._body(system, user, False),
        )
        if response.status_code >= 400:
            hint = {
                401: " (key rejected: create a Console key at opencode.ai/console)",
                402: " (no credits, or a Go key on the Console base path)",
                404: " (LLM_BASE_URL is wrong; use the base without /chat/completions)",
            }.get(response.status_code, "")
            raise RuntimeError(
                f"LLM HTTP {response.status_code}{hint}: {response.text[:300]}"
            )

        parsed = response.json()
        content = (
            ((parsed.get("choices") or [{}])[0].get("message") or {})
            .get("content")
            or ""
        ).strip()
        if not content:
            raise RuntimeError("LLM returned an empty answer")
        return content

    async def stream(self, system: str, user: str) -> AsyncIterator[str]:
        async with self._client.stream(
            "POST",
            self._url,
            headers=self._headers(),
            json=self._body(system, user, True),
        ) as response:
            if response.status_code >= 400:
                body = (await response.aread()).decode("utf-8", errors="replace")
                raise RuntimeError(
                    f"LLM HTTP {response.status_code}: {body[:200]}"
                )

            async for line in response.aiter_lines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                try:
                    value = json.loads(data)
                except json.JSONDecodeError:
                    continue
                delta = (
                    ((value.get("choices") or [{}])[0].get("delta") or {}).get("content")
                    or ""
                )
                if delta:
                    yield delta
