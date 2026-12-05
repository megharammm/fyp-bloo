"""Crawl HTML sources with politeness and change detection.

The crawler fetches pages with httpx, extracts the readable part with the same
BeautifulSoup heuristics as the parser, hashes the normalised text, and diffs it
against the live documents for the source. Nothing is ever hard-deleted: a
changed page archives the previous row and inserts the next version, a removed
page is archived.

Politeness is not optional: robots.txt is checked first, requests are spaced one
second apart per host, and a page cap stops a crawl instead of letting it run
forever.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
from uuid import UUID

import asyncpg
import httpx
from bs4 import BeautifulSoup, Tag

from bloo.core.config import Config
from bloo.ingest.storage import Storage
from bloo.parse.blocks import ParsedDoc
from bloo.parse.html import collapse, content_root, parse_html

log = logging.getLogger("bloo.crawl")

USER_AGENT = "BlooAI/0.1 (+campus)"
DEFAULT_DELAY = 1.0
DEFAULT_MAX_DEPTH = 2
DEFAULT_MAX_PAGES = 200

_HTML_TYPES = {"text/html", "application/xhtml+xml"}
_BOILERPLATE = ("nav", "footer", "aside", "script", "style", "noscript", "form")
_BINARY_SUFFIXES = {
    "7z", "avi", "bmp", "bz2", "css", "csv", "doc", "docx", "eot", "epub",
    "gif", "gz", "ico", "jpeg", "jpg", "js", "json", "m4a", "m4v", "mkv",
    "mov", "mp3", "mp4", "mpeg", "mpg", "odp", "ods", "odt", "ogg", "ogv",
    "otf", "pdf", "png", "ppt", "pptx", "rar", "rss", "svg", "tar", "tif",
    "tiff", "ttf", "txt", "wav", "webm", "webp", "woff", "woff2", "xls",
    "xlsx", "xml", "zip",
}
_CONFIG_KEYS = {
    "start", "allow", "deny", "max_depth", "max_pages", "selector", "category",
}


class CrawlError(RuntimeError):
    """The crawl cannot continue (bad config, robots denial, page cap)."""


class PageError(RuntimeError):
    """One page could not be extracted; the crawl continues with the rest."""


@dataclass(slots=True)
class CrawlSettings:
    start: list[str]
    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)
    max_depth: int = DEFAULT_MAX_DEPTH
    max_pages: int = DEFAULT_MAX_PAGES
    selector: str | None = None
    category: str = "general"

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> CrawlSettings:
        if not isinstance(config, Mapping):
            raise CrawlError("source config must be an object")
        unknown = sorted(set(config) - _CONFIG_KEYS)
        if unknown:
            raise CrawlError("unknown crawl config key(s): " + ", ".join(unknown))

        starts = _string_list(config.get("start"), "start")
        if not starts:
            raise CrawlError("crawl config needs at least one start URL")
        starts = [normalize_url(item) for item in starts]

        allow = _string_list(config.get("allow"), "allow")
        deny = _string_list(config.get("deny"), "deny")
        for pattern in allow + deny:
            try:
                re.compile(pattern)
            except re.error as error:
                raise CrawlError(f"invalid regex {pattern!r}: {error}") from error

        selector_value = config.get("selector")
        if selector_value is not None and not isinstance(selector_value, str):
            raise CrawlError("selector must be a string")
        selector = (selector_value or "").strip() or None
        if selector is not None:
            try:
                BeautifulSoup("", "lxml").select_one(selector)
            except Exception as error:
                raise CrawlError(f"invalid selector {selector!r}: {error}") from error

        category_value = config.get("category", "general")
        if not isinstance(category_value, str):
            raise CrawlError("category must be a string")

        return cls(
            start=starts,
            allow=allow,
            deny=deny,
            max_depth=_as_int(
                config.get("max_depth"), "max_depth", DEFAULT_MAX_DEPTH, 0, 10
            ),
            max_pages=_as_int(
                config.get("max_pages"), "max_pages", DEFAULT_MAX_PAGES, 1, 1000
            ),
            selector=selector,
            category=category_value.strip() or "general",
        )


@dataclass(slots=True)
class CrawledPage:
    url: str
    title: str
    html: bytes
    text_hash: str
    text: str
    links: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CrawlResult:
    pages: list[CrawledPage]
    errors: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CrawlReport:
    source_id: str
    new: int = 0
    changed: int = 0
    unchanged: int = 0
    removed: int = 0
    queued: int = 0
    pages: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "new": self.new,
            "changed": self.changed,
            "unchanged": self.unchanged,
            "removed": self.removed,
            "queued": self.queued,
            "pages": self.pages,
            "errors": self.errors,
        }


class PageFetcher(Protocol):
    async def allowed(self, url: str) -> bool: ...

    async def get(self, url: str) -> httpx.Response: ...


def normalize_url(url: str) -> str:
    """Return the stable identity of a URL.

    Fragments are dropped, the scheme/host are lower-cased, default ports and
    trailing slashes are removed, dot segments are collapsed, and query pairs
    are sorted so link order cannot create duplicate documents.
    """

    raw = (url or "").strip()
    if not raw:
        raise CrawlError("empty URL")
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise CrawlError(f"unsupported URL scheme: {raw}")
    host = (parts.hostname or "").lower()
    if not host:
        raise CrawlError(f"URL has no host: {raw}")
    try:
        port = parts.port
    except ValueError as error:
        raise CrawlError(f"invalid port in URL: {raw}") from error

    netloc = host
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{host}:{port}"

    segments: list[str] = []
    for segment in parts.path.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if segments:
                segments.pop()
            continue
        segments.append(segment)
    path = "/" + "/".join(segments)

    query = "&".join(sorted(pair for pair in parts.query.split("&") if pair))
    return urlunsplit((scheme, netloc, path, query, ""))


def normalized_text(parsed: ParsedDoc) -> str:
    parts: list[str] = []
    for block in parsed.blocks:
        text = collapse(block.text)
        if not text:
            continue
        if block.kind == "heading":
            level = max(1, min(6, block.level))
            parts.append("#" * level + " " + text)
        else:
            parts.append(text)
    return "\n".join(parts)


def extract_page(
    url: str,
    data: bytes,
    selector: str | None = None,
    *,
    base_url: str | None = None,
) -> CrawledPage:
    """Extract the readable part of one HTML page.

    Links are collected before boilerplate is removed so navigation can still
    be followed. The stored HTML is the cleaned content wrapped in an article,
    which is exactly what the ingestion parser will see later.
    """

    soup = BeautifulSoup(
        data.decode("utf-8", errors="replace").lstrip("\ufeff"), "lxml"
    )
    root = content_root(soup, selector)
    title = _page_title(soup, root, url)
    link_base = base_url or url

    links: list[str] = []
    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href")
        if not isinstance(href, str):
            continue
        value = href.strip()
        if not value or value.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        try:
            links.append(normalize_url(urljoin(link_base, value)))
        except CrawlError:
            continue

    for element in root.find_all(_BOILERPLATE):
        element.decompose()

    inner = root.decode_contents()
    cleaned = (
        "<!doctype html><html><head><meta charset=\"utf-8\"></head>"
        f"<body><article>{inner}</article></body></html>"
    ).encode()

    parsed = parse_html(cleaned)
    text = normalized_text(parsed)
    if not text.strip():
        raise PageError(f"{url}: no extractable text")

    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return CrawledPage(
        url=url,
        title=title,
        html=cleaned,
        text_hash=digest,
        text=text,
        links=links,
    )


def _page_title(soup: BeautifulSoup, root: Tag, url: str) -> str:
    for candidate in (soup.find("title"), root.find("h1")):
        if candidate is not None:
            text = collapse(candidate.get_text())
            if text:
                return text
    tail = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    tail = tail.replace("-", " ").replace("_", " ").strip()
    return tail or url


def _string_list(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items: list[Any] = [value]
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        items = list(value)
    else:
        raise CrawlError(f"{name} must be a string or a list of strings")

    out: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise CrawlError(f"{name} must contain only strings")
        text = item.strip()
        if text:
            out.append(text)
    return out


def _as_int(value: Any, name: str, default: int, low: int, high: int) -> int:
    if value is None:
        return default
    if isinstance(value, (bool, float)):
        raise CrawlError(f"{name} must be an integer")
    try:
        number = int(value)
    except (TypeError, ValueError) as error:
        raise CrawlError(f"{name} must be an integer") from error
    if number < low or number > high:
        raise CrawlError(f"{name} must be between {low} and {high}")
    return number


def _host_key(url: str) -> str:
    return urlsplit(url).netloc.lower()


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _matches(target: str, patterns: Sequence[str]) -> bool:
    return any(re.search(pattern, target) is not None for pattern in patterns)


def _wanted(url: str, settings: CrawlSettings, hosts: set[str]) -> bool:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return False
    if parts.netloc.lower() not in hosts:
        return False

    path = parts.path or "/"
    last = path.rsplit("/", 1)[-1]
    suffix = last.rsplit(".", 1)[-1].lower() if "." in last else ""
    if suffix in _BINARY_SUFFIXES:
        return False

    target = path + (("?" + parts.query) if parts.query else "")
    if settings.deny and _matches(target, settings.deny):
        return False
    return not settings.allow or _matches(target, settings.allow)


class HttpFetcher:
    """httpx-backed fetcher with robots.txt caching and per-host throttling."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        delay: float = DEFAULT_DELAY,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client or httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(20.0),
            headers={"User-Agent": USER_AGENT},
        )
        self._owns_client = client is None
        self._delay = max(0.0, delay)
        self._clock = clock
        self._sleep = sleep
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser] = {}

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def get(self, url: str) -> httpx.Response:
        await self._throttle(_host_key(url))
        return await self._client.get(url, headers={"User-Agent": USER_AGENT})

    async def allowed(self, url: str) -> bool:
        origin = _origin(url)
        parser = self._robots.get(origin)
        if parser is None:
            parser = await self._load_robots(origin)
            self._robots[origin] = parser
        return parser.can_fetch(USER_AGENT, url)

    async def _throttle(self, host: str) -> None:
        if self._delay <= 0:
            return
        last = self._last_request.get(host)
        if last is not None:
            wait = self._delay - (self._clock() - last)
            if wait > 0:
                await self._sleep(wait)
        self._last_request[host] = self._clock()

    async def _load_robots(self, origin: str) -> RobotFileParser:
        parser = RobotFileParser()
        try:
            response = await self.get(origin + "/robots.txt")
        except httpx.HTTPError as error:
            raise CrawlError(f"robots.txt unavailable for {origin}: {error}") from error

        if 200 <= response.status_code < 300:
            parser.parse(response.text.splitlines())
        elif response.status_code in (404, 410):
            parser.allow_all = True  # pyright: ignore[reportAttributeAccessIssue]
        else:
            # 401/403/429/5xx: fail closed. A site that will not tell us its
            # rules is treated as off limits, and the caller gets a clear error.
            parser.disallow_all = True  # pyright: ignore[reportAttributeAccessIssue]
        return parser


async def crawl_site(settings: CrawlSettings, fetcher: PageFetcher) -> CrawlResult:
    """Breadth-first crawl of one source, returning pages and soft errors."""

    starts = [normalize_url(item) for item in settings.start]
    if not starts:
        raise CrawlError("crawl config needs at least one start URL")

    hosts = {_host_key(url) for url in starts}
    queue: deque[tuple[str, int]] = deque((url, 0) for url in starts)
    seen: set[str] = set(starts)
    processed: set[str] = set()
    pages: list[CrawledPage] = []
    errors: list[str] = []

    while queue:
        url, depth = queue.popleft()
        if url in processed:
            continue
        processed.add(url)

        if not await fetcher.allowed(url):
            if depth == 0:
                raise CrawlError(
                    f"robots.txt disallows crawling {url} (user-agent {USER_AGENT})"
                )
            continue

        try:
            response = await fetcher.get(url)
        except httpx.HTTPError as error:
            errors.append(f"{url}: {error}")
            continue

        if response.status_code != 200:
            errors.append(f"{url}: HTTP {response.status_code}")
            continue

        content_type = (
            response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        )
        if content_type not in _HTML_TYPES:
            errors.append(
                f"{url}: unsupported content-type {content_type or 'unknown'}"
            )
            continue

        final_url = url
        try:
            final_url = normalize_url(str(response.url))
        except (RuntimeError, CrawlError):
            # Test doubles and a few transports do not attach a request.
            final_url = url
        if final_url != url and final_url in processed:
            # A redirect landed on a page we already handled (or queued).
            continue
        processed.add(final_url)
        seen.add(final_url)
        if depth == 0:
            # A start URL often redirects to www. Follow links on the host the
            # content actually lives on, otherwise the crawl stops at page one.
            hosts.add(_host_key(final_url))

        try:
            page = extract_page(
                url, response.content, settings.selector, base_url=final_url
            )
        except PageError as error:
            errors.append(str(error))
            continue

        pages.append(page)
        if len(pages) > settings.max_pages:
            raise CrawlError(
                f"page cap of {settings.max_pages} exceeded at {url}"
            )

        if depth >= settings.max_depth:
            continue

        for link in page.links:
            if link in seen or not _wanted(link, settings, hosts):
                continue
            if len(seen) >= settings.max_pages:
                raise CrawlError(
                    f"page cap of {settings.max_pages} reached while discovering {link}"
                )
            seen.add(link)
            queue.append((link, depth + 1))

    if not pages:
        detail = "; ".join(errors[:3]) or "no pages matched the config"
        raise CrawlError(f"crawl failed: {detail}")

    return CrawlResult(pages=pages, errors=errors)


def _source_config(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as error:
            raise CrawlError("source config is not valid JSON") from error
    else:
        parsed = value
    if not isinstance(parsed, dict):
        raise CrawlError("source config must be an object")
    return parsed


async def crawl_source(
    pool: asyncpg.Pool,
    cfg: Config,
    source_id: UUID,
    *,
    fetcher: PageFetcher | None = None,
) -> CrawlReport:
    """Crawl one source and apply the diff to documents.

    The whole diff is one transaction. New and changed pages are enqueued for
    ingestion; removed pages are archived. The report is stored in
    app_settings.last_crawl_report for the admin console.
    """

    row = await pool.fetchrow(
        "select id, name, kind, config from sources where id = $1", source_id
    )
    if row is None:
        raise LookupError(f"source {source_id} not found")
    if row["kind"] not in ("crawl", "url"):
        raise CrawlError(f"source {row['name']!r} is not a crawl source")

    settings = CrawlSettings.from_config(_source_config(row["config"]))

    owned: HttpFetcher | None = None
    active = fetcher
    if active is None:
        owned = HttpFetcher()
        active = owned
    try:
        result = await crawl_site(settings, active)
    finally:
        if owned is not None:
            await owned.aclose()

    storage = Storage(cfg.data_dir / "raw")
    rows = await pool.fetch(
        """
        select id, canonical_url, file_hash, version
          from documents
         where source_id = $1
           and canonical_url is not null
           and status <> 'archived'
        """,
        source_id,
    )
    live: dict[str, asyncpg.Record] = {}
    for live_row in rows:
        live[normalize_url(live_row["canonical_url"])] = live_row

    report = CrawlReport(
        source_id=str(source_id),
        pages=len(result.pages),
        errors=list(result.errors),
    )
    seen: set[str] = set()

    async with pool.acquire() as conn, conn.transaction():
        for page in result.pages:
            seen.add(page.url)
            previous = live.get(page.url)

            if previous is not None and previous["file_hash"] == page.text_hash:
                await conn.execute(
                    "update documents set last_verified_at = current_date where id = $1",
                    previous["id"],
                )
                report.unchanged += 1
                continue

            stored = storage.put(page.html, "html")
            if previous is not None:
                await conn.execute(
                    "update documents set status = 'archived', updated_at = now() "
                    "where id = $1",
                    previous["id"],
                )
                version = int(previous["version"]) + 1
                report.changed += 1
            else:
                previous_version = await conn.fetchval(
                    "select coalesce(max(version), 0) from documents "
                    "where source_id = $1 and canonical_url = $2",
                    source_id,
                    page.url,
                )
                version = int(previous_version) + 1
                report.new += 1

            document_id = await conn.fetchval(
                """
                insert into documents
                    (source_id, title, canonical_url, file_path, file_hash, mime,
                     kind, category, status, version, last_verified_at)
                values ($1, $2, $3, $4, $5, 'text/html', 'html', $6,
                        'processing', $7, current_date)
                returning id
                """,
                source_id,
                page.title,
                page.url,
                stored.relative,
                page.text_hash,
                settings.category,
                version,
            )
            await conn.execute(
                "insert into jobs (kind, document_id, payload) "
                "values ('ingest', $1, $2::jsonb)",
                document_id,
                json.dumps(
                    {
                        "file": page.title,
                        "url": page.url,
                        "crawl": "changed" if previous is not None else "new",
                    }
                ),
            )
            report.queued += 1

        for url, previous in live.items():
            if url in seen:
                continue
            await conn.execute(
                "update documents set status = 'archived', updated_at = now() "
                "where id = $1",
                previous["id"],
            )
            report.removed += 1

        await conn.execute(
            "update sources set last_synced_at = now() where id = $1", source_id
        )

        payload = {
            **report.as_dict(),
            "source": row["name"],
            "at": datetime.now(UTC).isoformat(),
        }
        await conn.execute(
            """
            insert into app_settings (key, value, updated_at)
            values ('last_crawl_report', $1::jsonb, now())
            on conflict (key) do update
                set value = excluded.value, updated_at = now()
            """,
            json.dumps(payload),
        )

    log.info(
        "crawl source=%s pages=%s new=%s changed=%s unchanged=%s removed=%s",
        source_id,
        report.pages,
        report.new,
        report.changed,
        report.unchanged,
        report.removed,
    )
    return report
