"""FastAPI application factory and lifecycle."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape

from bloo.api.routes import admin, chat, documents, sources, thx01
from bloo.api.state import AppState
from bloo.core.config import load_config
from bloo.core.db import connect, migrate
from bloo.rag.embed import build


def _templates() -> Environment:
    root = Path(__file__).resolve().parents[3] / "templates"
    return Environment(
        loader=FileSystemLoader(str(root)),
        autoescape=select_autoescape(["html", "xml"]),
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = load_config()
    pool = await connect(cfg.database_url)
    if cfg.auto_migrate:
        await migrate(pool)
    embedder = build(cfg)
    app.state.bloo = AppState(
        pool=pool,
        cfg=cfg,
        embedder=embedder,
        templates=_templates(),
    )
    try:
        yield
    finally:
        await pool.close()


app = FastAPI(title="Bloo AI", version="0.1.0", lifespan=lifespan)

app.include_router(chat.router)
app.include_router(admin.router)
app.include_router(documents.router)
app.include_router(sources.router)
app.include_router(thx01.router)

_static = Path(__file__).resolve().parents[3] / "static"
if _static.exists():
    app.mount("/static", StaticFiles(directory=str(_static)), name="static")


@app.get("/health")
async def health(request: Request):
    state: AppState = request.app.state.bloo
    try:
        db_ok = bool(await state.pool.fetchval("select true"))
    except Exception:
        db_ok = False

    body = {
        "service": "bloo-ai",
        "status": "ok" if db_ok else "degraded",
        "db": db_ok,
        "halx_configured": bool((state.cfg.halx_api_key or "").strip()),
        "llm_configured": bool((state.cfg.llm_api_key or "").strip()),
        "decider": state.cfg.decider,
        "version": "0.1.0",
    }
    return JSONResponse(status_code=200 if db_ok else 503, content=body)


@app.get("/api/version")
async def version():
    return {
        "service": "bloo-ai",
        "version": "0.1.0",
        "commit": "dev",
        "build": "python-port",
    }
