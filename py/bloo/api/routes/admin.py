"""Admin page and content sync."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from bloo.api.state import AppState
from bloo.ingest.sync import sync_content

router = APIRouter()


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
