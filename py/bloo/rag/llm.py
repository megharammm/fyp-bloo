"""Chat completions client (OpenAI-compatible), streaming and non-streaming."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx

from bloo.core.config import Config

_HINTS = {
    401: " (the key was rejected: check LLM_API_KEY for this provider)",
    402: " (the key authenticated but this endpoint has no credits)",
    404: " (LLM_BASE_URL or LLM_MODEL is wrong; use the base without /chat/completions)",
    410: " (LLM_MODEL is retired by the provider; pick a model the account still serves)",
    429: " (rate limited: wait, or send fewer requests per minute)",
}


_RETRY_STATUSES = frozenset({429, 503})
_MAX_ATTEMPTS = 3


def _hint(status: int) -> str:
    return _HINTS.get(status, "")


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    """Honour Retry-After when the provider sends it, else back off 2s, 4s."""

    header = response.headers.get("retry-after", "").strip()
    if header.isdigit():
        return min(float(header), 30.0)
    return min(2.0 * (attempt + 1), 30.0)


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
        self._opencode = "opencode.ai" in url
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

    def _body(self, system: str, user: str, stream: bool) -> dict[str, object]:
        body: dict[str, object] = {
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
            # Honoured by vLLM/NIM/SGLang; ignored by OpenAI and OpenCode.
            # MiniMax on NIM otherwise spends the whole budget on hidden
            # reasoning and returns an empty content field.
            body["chat_template_kwargs"] = {"thinking": False}
        return body

    def _headers(self) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._key}"}
        if self._opencode:
            headers["x-opencode-session"] = "bloo-chat"
        return headers

    async def _post(self, body: dict[str, object]) -> httpx.Response:
        response = await self._client.post(self._url, headers=self._headers(), json=body)
        for attempt in range(_MAX_ATTEMPTS - 1):
            if response.status_code not in _RETRY_STATUSES:
                return response
            await asyncio.sleep(_retry_delay(response, attempt))
            response = await self._client.post(
                self._url, headers=self._headers(), json=body
            )
        return response

    async def complete(self, system: str, user: str) -> str:
        last_error: Exception | None = None
        for attempt in range(_MAX_ATTEMPTS):
            response = await self._post(self._body(system, user, False))
            if response.status_code >= 400:
                raise RuntimeError(
                    f"LLM HTTP {response.status_code}{_hint(response.status_code)}: "
                    f"{response.text[:300]}"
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
            if attempt < _MAX_ATTEMPTS - 1:
                await asyncio.sleep(1)

        raise last_error or RuntimeError("LLM returned an empty answer")

    async def stream(self, system: str, user: str) -> AsyncIterator[str]:
        body = self._body(system, user, True)
        for attempt in range(_MAX_ATTEMPTS):
            async with self._client.stream(
                "POST",
                self._url,
                headers=self._headers(),
                json=body,
            ) as response:
                if (
                    response.status_code in _RETRY_STATUSES
                    and attempt < _MAX_ATTEMPTS - 1
                ):
                    await response.aread()
                    await asyncio.sleep(_retry_delay(response, attempt))
                    continue
                if response.status_code >= 400:
                    detail = (await response.aread()).decode("utf-8", errors="replace")
                    raise RuntimeError(
                        f"LLM HTTP {response.status_code}{_hint(response.status_code)}: "
                        f"{detail[:200]}"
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
                        ((value.get("choices") or [{}])[0].get("delta") or {}).get(
                            "content"
                        )
                        or ""
                    )
                    if delta:
                        yield delta
                return