"""Admin document API: list, detail, chunks, metadata, lifecycle, jobs, stats."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from bloo.api.state import AppState
from bloo.ingest.queue import enqueue
from bloo.ingest.storage import Storage

router = APIRouter()

_MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "html": "text/html",
    "md": "text/markdown",
}
_KINDS = {
    "pdf": "pdf",
    "docx": "docx",
    "html": "html",
    "htm": "html",
    "md": "md",
    "markdown": "md",
    "txt": "txt",
    "text": "txt",
}


class PatchBody(BaseModel):
    title: str | None = None
    category: str | None = None
    valid_until: str | None = None
    last_verified_at: str | None = None


def _state(request: Request) -> AppState:
    return request.app.state.bloo


def _error(status: int, message: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message, **extra})


def _job(row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "document_id": row["document_id"],
        "state": row["state"],
        "progress": row["progress"],
        "stage": row["stage"],
        "attempts": row["attempts"],
        "error": row["error"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


@router.post("/api/admin/documents")
async def upload(
    request: Request, files: Annotated[list[UploadFile], File(alias="file")]
):
    state = _state(request)
    storage = Storage(state.cfg.data_dir / "raw")
    results: list[dict] = []

    for upload in files:
        filename = (upload.filename or "upload").strip()
        ext = Path(filename).suffix.lstrip(".").lower()
        kind = _KINDS.get(ext)
        if kind is None:
            return _error(
                415,
                f"unsupported file type '.{ext}' for {filename}",
                supported=["pdf", "docx", "html", "md", "txt"],
            )

        data = await upload.read()
        if not data:
            return _error(400, f"{filename} is empty")

        try:
            stored = storage.put(data, ext)
        except OSError as error:
            return _error(500, f"cannot store {filename}: {error}")

        existing = await state.pool.fetchval(
            "select id from documents where file_hash = $1 and status <> 'archived'",
            stored.hash,
        )
        if existing is not None:
            results.append(
                {
                    "document_id": existing,
                    "file": filename,
                    "hash": stored.hash,
                    "duplicate": True,
                }
            )
            continue

        document_id = await state.pool.fetchval(
            """
            insert into documents (title, file_path, file_hash, mime, kind, category, status)
            values ($1, $2, $3, $4, $5, 'general', 'processing')
            returning id
            """,
            filename,
            stored.relative,
            stored.hash,
            _MIME.get(kind, "text/plain"),
            kind,
        )
        job_id = await enqueue(state.pool, "ingest", document_id, {"file": filename})
        results.append(
            {
                "document_id": document_id,
                "job_id": job_id,
                "file": filename,
                "hash": stored.hash,
                "duplicate": False,
            }
        )

    return JSONResponse(status_code=202, content=jsonable_encoder({"uploaded": results}))


@router.get("/api/admin/documents")
async def list_documents(
    request: Request,
    q: str = "",
    status: str = "",
    kind: str = "",
    category: str = "",
    limit: int = 50,
    offset: int = 0,
):
    state = _state(request)
    limit = max(1, min(200, limit))
    offset = max(0, offset)
    pattern = f"%{q.strip()}%"

    total = await state.pool.fetchval(
        """
        select count(*) from documents d
         where ($1 = '' or d.title ilike $2)
           and ($3 = '' or d.status = $3)
           and ($4 = '' or d.kind = $4)
           and ($5 = '' or d.category = $5)
        """,
        q,
        pattern,
        status,
        kind,
        category,
    )

    rows = await state.pool.fetch(
        """
        select d.id, d.title, d.status, d.kind, d.category, d.page_count,
               d.created_at, d.updated_at, d.error, d.source_path, d.version,
               d.canonical_url, d.source_id,
               (select count(*) from chunks c where c.document_id = d.id) as chunks
          from documents d
         where ($1 = '' or d.title ilike $2)
           and ($3 = '' or d.status = $3)
           and ($4 = '' or d.kind = $4)
           and ($5 = '' or d.category = $5)
         order by d.created_at desc
         limit $6 offset $7
        """,
        q,
        pattern,
        status,
        kind,
        category,
        limit,
        offset,
    )

    documents = [
        {
            "id": row["id"],
            "title": row["title"],
            "status": row["status"],
            "kind": row["kind"],
            "category": row["category"],
            "page_count": row["page_count"],
            "chunks": row["chunks"],
            "error": row["error"],
            "source_path": row["source_path"],
            "canonical_url": row["canonical_url"],
            "source_id": row["source_id"],
            "version": row["version"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        for row in rows
    ]

    return {"documents": documents, "total": total, "limit": limit, "offset": offset}


@router.get("/api/admin/documents/{document_id}")
async def detail(request: Request, document_id: UUID):
    state = _state(request)
    row = await state.pool.fetchrow(
        """
        select d.id, d.title, d.status, d.kind, d.category, d.page_count,
               d.created_at, d.updated_at, d.error, d.source_path, d.version,
               d.valid_until, d.last_verified_at, d.file_hash, d.file_path,
               d.canonical_url, d.source_id,
               (select count(*) from chunks c where c.document_id = d.id) as chunks
          from documents d where d.id = $1
        """,
        document_id,
    )
    if row is None:
        return _error(404, "document not found")

    jobs = await state.pool.fetch(
        """
        select id, kind, document_id, state, progress, stage, attempts, error,
               created_at, started_at, finished_at
          from jobs where document_id = $1
         order by created_at desc limit 20
        """,
        document_id,
    )

    document = {
        "id": row["id"],
        "title": row["title"],
        "status": row["status"],
        "kind": row["kind"],
        "category": row["category"],
        "page_count": row["page_count"],
        "chunks": row["chunks"],
        "error": row["error"],
        "source_path": row["source_path"],
        "canonical_url": row["canonical_url"],
        "source_id": row["source_id"],
        "version": row["version"],
        "file_hash": row["file_hash"],
        "file_path": row["file_path"],
        "valid_until": row["valid_until"].isoformat() if row["valid_until"] else None,
        "last_verified_at": (
            row["last_verified_at"].isoformat() if row["last_verified_at"] else None
        ),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }

    return {"document": document, "jobs": [_job(job) for job in jobs]}


@router.get("/api/admin/documents/{document_id}/chunks")
async def chunks(
    request: Request, document_id: UUID, offset: int = 0, limit: int = 20
):
    state = _state(request)
    limit = max(1, min(100, limit))
    offset = max(0, offset)

    total = await state.pool.fetchval(
        "select count(*) from chunks where document_id = $1", document_id
    )
    rows = await state.pool.fetch(
        """
        select id, ord, text, section_path, page_from, page_to, chunk_type, token_count
          from chunks where document_id = $1 order by ord limit $2 offset $3
        """,
        document_id,
        limit,
        offset,
    )
    items = [
        {
            "id": row["id"],
            "ord": row["ord"],
            "text": row["text"],
            "section_path": row["section_path"],
            "page_from": row["page_from"],
            "page_to": row["page_to"],
            "chunk_type": row["chunk_type"],
            "token_count": row["token_count"],
        }
        for row in rows
    ]
    return {"chunks": items, "total": total, "limit": limit, "offset": offset}


@router.patch("/api/admin/documents/{document_id}")
async def patch(request: Request, document_id: UUID, body: PatchBody):
    state = _state(request)
    fields = body.model_fields_set

    set_valid = "valid_until" in fields
    valid = (body.valid_until or "").strip() or None if set_valid else None
    set_verified = "last_verified_at" in fields
    verified = (body.last_verified_at or "").strip() or None if set_verified else None

    row = await state.pool.fetchval(
        """
        update documents set
            title = coalesce($2, title),
            category = coalesce($3, category),
            valid_until = case when $4 then $5::text::date else valid_until end,
            last_verified_at = case when $6 then $7::text::date else last_verified_at end,
            updated_at = now()
          where id = $1
        returning id
        """,
        document_id,
        (body.title or "").strip() or None if "title" in fields else None,
        (body.category or "").strip() or None if "category" in fields else None,
        set_valid,
        valid,
        set_verified,
        verified,
    )
    if row is None:
        return _error(404, "document not found")
    return {"updated": True}


async def _current_status(state: AppState, document_id: UUID) -> str | None:
    return await state.pool.fetchval(
        "select status from documents where id = $1", document_id
    )


def _conflict(current: str, wanted: str) -> JSONResponse:
    return JSONResponse(
        status_code=409,
        content={
            "error": f"document is '{current}', expected {wanted}",
            "status": current,
        },
    )


@router.post("/api/admin/documents/{document_id}/publish")
async def publish(request: Request, document_id: UUID):
    state = _state(request)
    row = await state.pool.fetchval(
        """
        update documents set status = 'published', updated_at = now()
         where id = $1 and status in ('ready', 'published') returning id
        """,
        document_id,
    )
    if row is not None:
        return {"published": document_id}
    current = await _current_status(state, document_id)
    if current is None:
        return _error(404, "document not found")
    return _conflict(current, "'ready'")


@router.post("/api/admin/documents/{document_id}/unpublish")
async def unpublish(request: Request, document_id: UUID):
    state = _state(request)
    row = await state.pool.fetchval(
        """
        update documents set status = 'ready', updated_at = now()
         where id = $1 and status = 'published' returning id
        """,
        document_id,
    )
    if row is not None:
        return {"unpublished": document_id}
    current = await _current_status(state, document_id)
    if current is None:
        return _error(404, "document not found")
    return _conflict(current, "'published'")


@router.post("/api/admin/documents/{document_id}/archive")
async def archive(request: Request, document_id: UUID):
    state = _state(request)
    row = await state.pool.fetchval(
        """
        update documents set status = 'archived', updated_at = now()
         where id = $1 and status in ('ready', 'published', 'failed') returning id
        """,
        document_id,
    )
    if row is not None:
        return {"archived": document_id}
    current = await _current_status(state, document_id)
    if current is None:
        return _error(404, "document not found")
    return _conflict(current, "'ready' or 'published' or 'failed'")


@router.post("/api/admin/documents/{document_id}/reingest")
async def reingest(request: Request, document_id: UUID):
    state = _state(request)
    active = await state.pool.fetchval(
        "select count(*) from jobs where document_id = $1 and state in ('queued', 'running')",
        document_id,
    )
    if active > 0:
        return _error(409, "a job is already running for this document")

    row = await state.pool.fetchval(
        """
        update documents set status = 'processing', error = null, updated_at = now()
         where id = $1 and status <> 'archived' returning id
        """,
        document_id,
    )
    if row is None:
        return _error(404, "document not found or archived")

    job_id = await enqueue(state.pool, "ingest", document_id, {"reason": "reingest"})
    return JSONResponse(status_code=202, content=jsonable_encoder({"job_id": job_id}))


@router.get("/api/admin/jobs/{job_id}")
async def job(request: Request, job_id: UUID):
    state = _state(request)
    row = await state.pool.fetchrow(
        """
        select id, kind, document_id, state, progress, stage, attempts, error,
               created_at, started_at, finished_at
          from jobs where id = $1
        """,
        job_id,
    )
    if row is None:
        return _error(404, "job not found")
    return _job(row)


@router.get("/api/admin/jobs")
async def jobs(request: Request, state_filter: str = "", limit: int = 20):
    # `state` is a reserved query name in some clients; accept both spellings.
    query_state = request.query_params.get("state", state_filter)
    state = _state(request)
    limit = max(1, min(100, limit))
    rows = await state.pool.fetch(
        """
        select id, kind, document_id, state, progress, stage, attempts, error,
               created_at, started_at, finished_at
          from jobs
         where ($1 = '' or state = $1)
         order by created_at desc limit $2
        """,
        query_state,
        limit,
    )
    return {"jobs": [_job(row) for row in rows]}


@router.get("/api/admin/stats")
async def stats(request: Request):
    state = _state(request)
    row = await state.pool.fetchrow(
        """
        select
            (select count(*) from documents) as documents,
            (select count(*) from documents where status = 'published') as published,
            (select count(*) from documents where status = 'ready') as ready,
            (select count(*) from documents where status = 'failed') as failed,
            (select count(*) from documents where status = 'processing') as processing,
            (select count(*) from chunks) as chunks,
            (select count(*) from messages
              where role = 'assistant' and created_at::date = current_date) as questions_today,
            (select count(*) from feedback where verdict = -1) as thumbs_down
        """
    )
    return {
        "documents": row["documents"],
        "published": row["published"],
        "ready": row["ready"],
        "failed": row["failed"],
        "processing": row["processing"],
        "chunks": row["chunks"],
        "questions_today": row["questions_today"],
        "thumbs_down": row["thumbs_down"],
    }


@router.delete("/api/admin/documents/{document_id}")
async def delete(request: Request, document_id: UUID):
    state = _state(request)
    active = await state.pool.fetchval(
        "select count(*) from jobs where document_id = $1 and state in ('queued', 'running')",
        document_id,
    )
    if active > 0:
        return _error(
            409, "a job is running for this document; wait or archive it first"
        )

    row = await state.pool.fetchrow(
        "select file_hash, file_path from documents where id = $1", document_id
    )
    if row is None:
        return _error(404, "document not found")

    file_path = row["file_path"]
    shared = 0
    if file_path:
        shared = await state.pool.fetchval(
            "select count(*) from documents where file_path = $1 and id <> $2",
            file_path,
            document_id,
        )

    await state.pool.execute("delete from documents where id = $1", document_id)

    files_removed = 0
    if file_path and not shared:
        path = state.cfg.data_dir / file_path
        if path.is_file():
            path.unlink()
            files_removed = 1
    elif not file_path:
        storage = Storage(state.cfg.data_dir / "raw")
        files_removed = storage.delete(row["file_hash"])

    return {"deleted": document_id, "files_removed": files_removed}
