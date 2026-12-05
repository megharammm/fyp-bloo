"""Admin crawl sources: list, create, update, delete and run."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import asyncpg
import httpx
from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from bloo.api.state import AppState
from bloo.ingest.crawl import CrawlError, CrawlSettings, crawl_source

router = APIRouter()

_KINDS = {"crawl", "url"}


class SourceBody(BaseModel):
    name: str
    kind: str = "crawl"
    config: dict[str, Any] = Field(default_factory=dict)


class SourcePatch(BaseModel):
    name: str | None = None
    kind: str | None = None
    config: dict[str, Any] | None = None


def _state(request: Request) -> AppState:
    return request.app.state.bloo


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})


def _config(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
    else:
        parsed = value
    return parsed if isinstance(parsed, dict) else {}


def _source(row: asyncpg.Record, live_documents: int = 0) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "name": row["name"],
        "config": _config(row["config"]),
        "created_at": row["created_at"],
        "last_synced_at": row["last_synced_at"],
        "live_documents": live_documents,
    }


def _validated(config: dict[str, Any]) -> CrawlSettings:
    return CrawlSettings.from_config(config)


@router.get("/api/admin/sources")
async def list_sources(request: Request):
    state = _state(request)
    rows = await state.pool.fetch(
        """
        select s.id, s.kind, s.name, s.config, s.created_at, s.last_synced_at,
               (select count(*) from documents d
                 where d.source_id = s.id and d.status <> 'archived') as live_documents
          from sources s
         order by s.created_at desc
        """
    )
    return {
        "sources": [
            _source(row, int(row["live_documents"])) for row in rows
        ]
    }


@router.post("/api/admin/sources")
async def create_source(request: Request, body: SourceBody):
    state = _state(request)
    name = body.name.strip()
    if not name:
        return _error(400, "name is required")
    kind = body.kind.strip() or "crawl"
    if kind not in _KINDS:
        return _error(400, "kind must be 'crawl' or 'url'")
    try:
        _validated(body.config)
    except CrawlError as error:
        return _error(400, str(error))

    try:
        row = await state.pool.fetchrow(
            """
            insert into sources (kind, name, config)
            values ($1, $2, $3::jsonb)
            returning id, kind, name, config, created_at, last_synced_at
            """,
            kind,
            name,
            json.dumps(body.config),
        )
    except asyncpg.UniqueViolationError:
        return _error(409, f"a source named {name!r} already exists")

    if row is None:
        return _error(500, "source could not be created")
    return JSONResponse(
        status_code=201, content=jsonable_encoder({"source": _source(row)})
    )


@router.get("/api/admin/sources/{source_id}")
async def source_detail(request: Request, source_id: UUID):
    state = _state(request)
    row = await state.pool.fetchrow(
        """
        select s.id, s.kind, s.name, s.config, s.created_at, s.last_synced_at,
               (select count(*) from documents d
                 where d.source_id = s.id and d.status <> 'archived') as live_documents
          from sources s where s.id = $1
        """,
        source_id,
    )
    if row is None:
        return _error(404, "source not found")

    documents = await state.pool.fetch(
        """
        select id, title, canonical_url, status, version, updated_at
          from documents where source_id = $1
         order by updated_at desc limit 100
        """,
        source_id,
    )
    return {
        "source": _source(row, int(row["live_documents"])),
        "documents": [
            {
                "id": item["id"],
                "title": item["title"],
                "canonical_url": item["canonical_url"],
                "status": item["status"],
                "version": item["version"],
                "updated_at": item["updated_at"],
            }
            for item in documents
        ],
    }


@router.patch("/api/admin/sources/{source_id}")
async def update_source(request: Request, source_id: UUID, body: SourcePatch):
    state = _state(request)
    row = await state.pool.fetchrow(
        "select id, kind, name, config, created_at, last_synced_at "
        "from sources where id = $1",
        source_id,
    )
    if row is None:
        return _error(404, "source not found")

    name = body.name.strip() if body.name is not None else row["name"]
    if not name:
        return _error(400, "name is required")
    kind = (body.kind or row["kind"]).strip()
    if kind not in _KINDS:
        return _error(400, "kind must be 'crawl' or 'url'")
    config = body.config if body.config is not None else _config(row["config"])
    try:
        _validated(config)
    except CrawlError as error:
        return _error(400, str(error))

    try:
        updated = await state.pool.fetchrow(
            """
            update sources
               set kind = $2, name = $3, config = $4::jsonb
             where id = $1
            returning id, kind, name, config, created_at, last_synced_at
            """,
            source_id,
            kind,
            name,
            json.dumps(config),
        )
    except asyncpg.UniqueViolationError:
        return _error(409, f"a source named {name!r} already exists")

    if updated is None:
        return _error(404, "source not found")
    return {"source": jsonable_encoder(_source(updated))}


@router.delete("/api/admin/sources/{source_id}")
async def delete_source(request: Request, source_id: UUID):
    state = _state(request)
    exists = await state.pool.fetchval(
        "select 1 from sources where id = $1", source_id
    )
    if not exists:
        return _error(404, "source not found")

    async with state.pool.acquire() as conn, conn.transaction():
        archived = await conn.fetchval(
            "select count(*) from documents "
            "where source_id = $1 and status <> 'archived'",
            source_id,
        )
        await conn.execute(
            "update documents set status = 'archived', updated_at = now() "
            "where source_id = $1 and status <> 'archived'",
            source_id,
        )
        await conn.execute("delete from sources where id = $1", source_id)

    return {"deleted": str(source_id), "archived": int(archived)}


@router.post("/api/admin/sources/{source_id}/crawl")
async def crawl(request: Request, source_id: UUID):
    state = _state(request)
    try:
        report = await crawl_source(state.pool, state.cfg, source_id)
    except LookupError as error:
        return _error(404, str(error))
    except CrawlError as error:
        return _error(400, str(error))
    except httpx.HTTPError as error:
        return _error(502, f"fetch failed: {error}")
    return jsonable_encoder(report.as_dict())
