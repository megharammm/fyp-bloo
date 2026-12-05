"""Admin page and content sync."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from bloo.api.state import AppState
from bloo.ingest.sync import sync_content

router = APIRouter()


class OfflineRequest(BaseModel):
    enabled: bool


def _flag(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().strip('"').lower() in ("1", "true", "yes")


@router.get("/api/admin/offline")
async def get_offline(request: Request):
    state: AppState = request.app.state.bloo
    value = await state.pool.fetchval(
        "select value from app_settings where key = 'offline_demo'"
    )
    return {"enabled": _flag(value)}


@router.post("/api/admin/offline")
async def set_offline(request: Request, body: OfflineRequest):
    state: AppState = request.app.state.bloo
    await state.pool.execute(
        """
        insert into app_settings (key, value, updated_at)
        values ('offline_demo', $1::jsonb, now())
        on conflict (key) do update
        set value = excluded.value, updated_at = now()
        """,
        "true" if body.enabled else "false",
    )
    return {"enabled": body.enabled}


@router.get("/admin")
async def admin_page(request: Request):
    state: AppState = request.app.state.bloo
    template = state.templates.get_template("admin.html")
    return HTMLResponse(content=template.render(version="0.1.0"))


@router.post("/api/admin/sync")
async def sync(request: Request):
    state: AppState = request.app.state.bloo
    try:
        report = await sync_content(state.pool, state.cfg)
    except Exception as error:
        return {"error": str(error)}
    return report.as_dict()
