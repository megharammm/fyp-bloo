"""Content sync: walk `content/`, diff against the database, ingest changes.

Identity is the file path, not the hash. A changed file archives the previous
row and inserts a new version; removed files are archived, never hard-deleted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import asyncpg

from bloo.core.config import Config
from bloo.ingest.queue import enqueue
from bloo.ingest.storage import Storage

_SUPPORTED = {
    "pdf": "pdf",
    "docx": "docx",
    "html": "html",
    "htm": "html",
    "md": "md",
    "markdown": "md",
    "txt": "txt",
}

_MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "html": "text/html",
    "md": "text/markdown",
}


@dataclass(slots=True)
class SyncReport:
    new: int = 0
    changed: int = 0
    unchanged: int = 0
    removed: int = 0
    queued: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "new": self.new,
            "changed": self.changed,
            "unchanged": self.unchanged,
            "removed": self.removed,
            "queued": self.queued,
            "skipped": self.skipped,
            "errors": self.errors,
        }


def _supported(ext: str) -> str | None:
    return _SUPPORTED.get(ext.lower())


def _mime_for(kind: str) -> str:
    return _MIME.get(kind, "text/plain")


def _should_skip(name: str) -> bool:
    lower = name.lower()
    return lower in ("readme.md", "manifest.json") or name.startswith(".")


def _collect(root: Path) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    if not root.exists():
        return out
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if _should_skip(path.name):
            continue
        if _supported(path.suffix.lstrip(".")) is None:
            continue
        rel = path.relative_to(root).as_posix()
        out.append((rel, path))
    out.sort(key=lambda item: item[0])
    return out


async def sync_content(pool: asyncpg.Pool, cfg: Config) -> SyncReport:
    storage = Storage(cfg.data_dir / "raw")
    files = _collect(cfg.content_dir)
    report = SyncReport()
    seen: set[str] = set()

    rows = await pool.fetch(
        "select source_path, file_hash, version, status from documents "
        "where source_path is not null and status <> 'archived'"
    )
    live = {row["source_path"]: (row["file_hash"], row["version"]) for row in rows}

    for rel, path in files:
        seen.add(rel)
        name = path.name or rel
        ext = path.suffix.lstrip(".")
        kind = _supported(ext)
        if kind is None:
            report.skipped += 1
            continue

        try:
            data = path.read_bytes()
        except OSError as error:
            report.errors.append(f"{rel}: {error}")
            continue

        try:
            stored = storage.put(data, ext)
        except OSError as error:
            report.errors.append(f"{rel}: {error}")
            continue

        if rel in live:
            old_hash, version = live[rel]
            if old_hash == stored.hash:
                report.unchanged += 1
                continue

            await pool.execute(
                "update documents set status = 'archived', updated_at = now() "
                "where source_path = $1 and status <> 'archived'",
                rel,
            )
            document_id = await pool.fetchval(
                """
                insert into documents
                    (title, file_path, file_hash, mime, kind, category, status,
                     source_path, version)
                values ($1, $2, $3, $4, $5, 'general', 'processing', $6, $7)
                returning id
                """,
                name,
                stored.relative,
                stored.hash,
                _mime_for(kind),
                kind,
                rel,
                version + 1,
            )
            await enqueue(
                pool, "ingest", document_id, {"file": name, "sync": "changed"}
            )
            report.changed += 1
            report.queued += 1
        else:
            # The same bytes may already exist as an upload or under an older
            # path. Adopt that live document instead of inserting a duplicate;
            # the unique index on file_hash is deliberate.
            existing = await pool.fetchval(
                "select id from documents "
                "where file_hash = $1 and status <> 'archived' limit 1",
                stored.hash,
            )
            if existing is not None:
                await pool.execute(
                    "update documents set source_path = $2, updated_at = now() "
                    "where id = $1",
                    existing,
                    rel,
                )
                report.unchanged += 1
                continue

            previous = await pool.fetchval(
                "select coalesce(max(version), 0) from documents where source_path = $1",
                rel,
            )
            document_id = await pool.fetchval(
                """
                insert into documents
                    (title, file_path, file_hash, mime, kind, category, status,
                     source_path, version)
                values ($1, $2, $3, $4, $5, 'general', 'processing', $6, $7)
                returning id
                """,
                name,
                stored.relative,
                stored.hash,
                _mime_for(kind),
                kind,
                rel,
                int(previous) + 1,
            )
            await enqueue(
                pool, "ingest", document_id, {"file": name, "sync": "new"}
            )
            report.new += 1
            report.queued += 1

    for rel in live:
        if rel not in seen:
            await pool.execute(
                "update documents set status = 'archived', updated_at = now() "
                "where source_path = $1 and status <> 'archived'",
                rel,
            )
            report.removed += 1

    await pool.execute(
        """
        insert into app_settings (key, value, updated_at)
        values ('last_sync_at', to_jsonb(now()), now())
        on conflict (key) do update set value = excluded.value, updated_at = now()
        """
    )

    return report
