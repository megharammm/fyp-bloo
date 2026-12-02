"""THX-01 console and proxy. The browser never learns the API key."""

from __future__ import annotations

import time
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from bloo.api.state import AppState

router = APIRouter()


class DecideBody(BaseModel):
    state: Any
    questions: Any
    model: str | None = None


def _state(request: Request) -> AppState:
    return request.app.state.bloo


def _base(state: AppState) -> str:
    return state.cfg.halx_base_url.strip().rstrip("/")


def _headers(state: AppState) -> dict[str, str]:
    key = (state.cfg.halx_api_key or "").strip()
    return {"Authorization": f"Bearer {key}"} if key else {}


@router.get("/thx01")
async def thx01_page(request: Request):
    state = _state(request)
    template = state.templates.get_template("thx01.html")
    return HTMLResponse(
        content=template.render(version="0.1.0", base_url=state.cfg.halx_base_url)
    )


@router.get("/api/thx01/status")
async def thx01_status(request: Request):
    state = _state(request)
    base = _base(state)
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{base}/v1/models", headers=_headers(state))
        try:
            models = response.json()
        except Exception:
            models = None
        return {
            "reachable": response.status_code < 400,
            "http_status": response.status_code,
            "base_url": base,
            "decider": state.cfg.decider,
            "models": models,
            "hint": (
                None
                if response.status_code < 400
                else "The endpoint answered, but not with 200. See http_status."
            ),
        }
    except Exception as error:
        return {
            "reachable": False,
            "base_url": base,
            "decider": state.cfg.decider,
            "error": str(error),
            "hint": (
                "THX-01 is not answering. Start it with scripts\\start-thx01.ps1 "
                "(host, recommended) or docker compose -p blooai --profile thx01 up -d thx01 "
                "(port 27812)."
            ),
        }


@router.post("/api/thx01/decide")
async def thx01_decide(request: Request, body: DecideBody):
    state = _state(request)
    if not isinstance(body.questions, dict):
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "questions must be a JSON object"},
        )

    base = _base(state)
    payload = {
        "model": body.model or "thx-01",
        "state": body.state,
        "questions": body.questions,
    }
    started = time.perf_counter()

    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            response = await client.post(
                f"{base}/v1/systemone", json=payload, headers=_headers(state)
            )
        elapsed = int((time.perf_counter() - started) * 1000)
        text = response.text
        try:
            upstream = response.json()
        except Exception:
            return JSONResponse(
                status_code=502,
                content={
                    "ok": False,
                    "elapsed_ms": elapsed,
                    "base_url": base,
                    "http_status": response.status_code,
                    "error": "upstream did not return JSON",
                    "body": text[:800],
                },
            )

        if response.status_code < 400:
            return {
                "ok": True,
                "elapsed_ms": elapsed,
                "base_url": base,
                "upstream": upstream,
            }

        return JSONResponse(
            status_code=502,
            content={
                "ok": False,
                "elapsed_ms": elapsed,
                "base_url": base,
                "http_status": response.status_code,
                "upstream": upstream,
                "hint": "The model server returned an error. Check the raw response.",
            },
        )
    except Exception as error:
        return JSONResponse(
            status_code=502,
            content={
                "ok": False,
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
                "base_url": base,
                "error": str(error),
                "hint": (
                    "THX-01 is not answering. Start it with scripts\\start-thx01.ps1 "
                    "(or the docker --profile thx01 service on port 27812)."
                ),
            },
        )
