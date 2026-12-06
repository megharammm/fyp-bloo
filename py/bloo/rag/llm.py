"""Chat completions client (OpenAI-compatible), streaming and non-streaming."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx

from bloo.core.config import Config


class LlmClient:
    def __init__(
        self,
        url: str,
        key: str,
        model: str,
        max_tokens: int = 500,
        disable_thinking: bool = False,
    ) -> None:
        self._url = url
        self._key = key
        self._model = model
        self._max_tokens = max_tokens
        self._disable_thinking = disable_thinking
        self._client = httpx.AsyncClient(
            timeout=180.0,
            headers={"User-Agent": "BlooAI/0.1.0"},
        )

    @classmethod
    def from_config(cls, cfg: Config) -> LlmClient:
        return cls(
            cfg.chat_url,
            cfg.require_llm(),
            cfg.llm_model,
            max_tokens=cfg.llm_max_tokens,
            disable_thinking=cfg.llm_disable_thinking,
        )

    def model(self) -> str:
        return self._model

    def _body(self, system: str, user: str, stream: bool) -> dict:
        body: dict = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.1,
            "max_tokens": self._max_tokens,
            "stream": stream,
        }
        if self._disable_thinking:
            # MiniMax/NIM otherwise spend the whole token budget on hidden
            # reasoning and return an empty content field.
            body["chat_template_kwargs"] = {"thinking": False}
        return body

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._key}",
            "x-opencode-session": "bloo-chat",
        }

    async def complete(self, system: str, user: str) -> str:
        last_error: Exception | None = None
        for attempt in range(3):
            response = await self._client.post(
                self._url,
                headers=self._headers(),
                json=self._body(system, user, False),
            )
            if response.status_code in (429, 503) and attempt < 2:
                delay = 2 * (attempt + 1)
                header = response.headers.get("retry-after", "").strip()
                if header.isdigit():
                    delay = min(int(header), 30)
                await asyncio.sleep(delay)
                continue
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
            if content:
                return content
            last_error = RuntimeError("LLM returned an empty answer")
            if attempt < 2:
                await asyncio.sleep(1)

        raise last_error or RuntimeError("LLM returned an empty answer")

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
