"""Student-only deployment. Never load the admin routers or run migrations here."""

import asyncio
import os
import ssl
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import gettempdir

import asyncpg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape

from bloo.api.routes import chat
from bloo.api.state import AppState
from bloo.core.config import load_config
from bloo.rag.embed import Embedder, build

ROOT = Path(__file__).resolve().parents[3]


class QueryEmbedder(Embedder):
    """Keep the homepage responsive while a cold function loads the BGE model."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = asyncio.Lock()
        self.model: Embedder | None = None

    async def embed_query(self, text: str) -> list[float]:
        async with self.lock:
            if self.model is None:
                self.model = await asyncio.to_thread(build, self.cfg)
        return await self.model.embed_query(text)


@asynccontextmanager
async def lifespan(app: FastAPI):
    url = os.getenv("BLOO_CHAT_URL")
    if not url or not os.getenv("LLM_API_KEY"):
        app.state.bloo = None
        yield
        return

    cfg = load_config()
    cfg.database_url = url
    cfg.data_dir = Path(gettempdir()) / "bloo"
    cfg.llm_base_url = "https://integrate.api.nvidia.com/v1"
    cfg.llm_model = "nvidia/nemotron-3.5-lightning-30b-a3b"
    cfg.llm_disable_thinking = True
    templates = Environment(
        loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape()
    )
    templates.globals["student_only"] = True
    async with asyncpg.create_pool(
        dsn=url,
        ssl=ssl.create_default_context(cafile=str(ROOT / "supabase-ca.crt")),
        min_size=0,
        max_size=2,
        timeout=10,
        command_timeout=15,
        max_inactive_connection_lifetime=20,
    ) as pool:
        app.state.bloo = AppState(pool, cfg, QueryEmbedder(cfg), templates, student_only=True)
        yield


async def configured(request: Request):
    if request.app.state.bloo is None:
        raise HTTPException(503, "Chat is not configured for this deployment.")


app = FastAPI(lifespan=lifespan, openapi_url=None)
app.include_router(chat.router, dependencies=[Depends(configured)])
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/health", dependencies=[Depends(configured)])
async def health(request: Request):
    try:
        await request.app.state.bloo.pool.fetchval("select 1 from searchable_chunks limit 1")
    except Exception:
        raise HTTPException(503, "Knowledge base unavailable") from None
    return {"status": "ok", "db": True}


@app.get("/rag-explained.html")
async def guide():
    return FileResponse(ROOT / "docs" / "rag-explained.html")
