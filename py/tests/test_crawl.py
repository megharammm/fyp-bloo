"""Crawler unit tests plus the local-site acceptance run.

The unit tests never touch the network or the database. The two integration
tests serve a real site from a temporary directory with http.server and use the
local blooai Postgres; they skip when that database is not running.
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import pytest
from bloo.core.config import Config
from bloo.core.db import connect, migrate
from bloo.ingest.crawl import (
    CrawlError,
    CrawlSettings,
    HttpFetcher,
    crawl_site,
    crawl_source,
    extract_page,
    normalize_url,
)

DATABASE_URL = os.environ.get(
    "BLOO_TEST_DATABASE_URL",
    "postgres://bloo:bloo_local@127.0.0.1:27432/blooai",
)


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeFetcher:
    def __init__(self, pages: dict[str, str], *, allowed: bool = True) -> None:
        self.pages = pages
        self.is_allowed = allowed
        self.requested: list[str] = []

    async def allowed(self, url: str) -> bool:
        return self.is_allowed

    async def get(self, url: str) -> httpx.Response:
        self.requested.append(url)
        body = self.pages.get(url)
        if body is None:
            return httpx.Response(
                404, text="missing", headers={"content-type": "text/html"}
            )
        return httpx.Response(
            200, text=body, headers={"content-type": "text/html"}
        )


def html_page(title: str, body: str, links: list[str] | None = None) -> str:
    anchors = "".join(f'<a href="{href}">{href}</a>' for href in (links or []))
    return (
        "<html><head><title>"
        + title
        + "</title></head><body><nav>menu</nav><main><h1>"
        + title
        + "</h1><p>"
        + body
        + "</p>"
        + anchors
        + "</main><footer>foot</footer></body></html>"
    )


def test_normalize_url_strips_noise() -> None:
    assert (
        normalize_url("HTTPS://Example.EDU:443/admissions/../fees/?b=2&a=1#top")
        == "https://example.edu/fees?a=1&b=2"
    )
    assert normalize_url("http://example.edu") == "http://example.edu/"
    assert normalize_url("http://example.edu/a/") == "http://example.edu/a"
    assert normalize_url("http://example.edu:8080/a") == "http://example.edu:8080/a"

    with pytest.raises(CrawlError, match="scheme"):
        normalize_url("mailto:hello@example.edu")
    with pytest.raises(CrawlError, match="host"):
        normalize_url("https:///missing-host")


def test_settings_validation() -> None:
    settings = CrawlSettings.from_config(
        {
            "start": "https://example.edu/admissions/",
            "allow": ["/admissions/.*"],
            "deny": ["/login"],
            "max_depth": "1",
            "max_pages": 5,
            "selector": "main",
        }
    )
    assert settings.start == ["https://example.edu/admissions"]
    assert settings.max_depth == 1
    assert settings.max_pages == 5
    assert settings.selector == "main"

    with pytest.raises(CrawlError, match="start"):
        CrawlSettings.from_config({})
    with pytest.raises(CrawlError, match="unknown"):
        CrawlSettings.from_config(
            {"start": ["https://example.edu/"], "max_page": 3}
        )
    with pytest.raises(CrawlError, match="max_pages"):
        CrawlSettings.from_config(
            {"start": ["https://example.edu/"], "max_pages": 0}
        )
    with pytest.raises(CrawlError, match="invalid regex"):
        CrawlSettings.from_config(
            {"start": ["https://example.edu/"], "allow": ["["]}
        )
    with pytest.raises(CrawlError, match="invalid selector"):
        CrawlSettings.from_config(
            {"start": ["https://example.edu/"], "selector": "main["}
        )


def test_extract_page_ignores_chrome_and_scripts() -> None:
    first = extract_page(
        "https://example.edu/fees",
        b"<html><head><title>Fees</title></head><body>"
        b"<nav>menu one</nav><main><h1>Fees</h1><p>Hostel is 48000</p>"
        b"<script>bad()</script></main><footer>foot</footer></body></html>",
    )
    second = extract_page(
        "https://example.edu/fees",
        b"<html><head><title>Fees</title></head><body>"
        b"<nav>menu two</nav><main><h1>Fees</h1><p>Hostel is 48000</p>"
        b"<script>worse()</script></main><footer>other</footer></body></html>",
    )
    assert first.text_hash == second.text_hash
    assert "menu" not in first.text
    assert "bad" not in first.text
    assert "Hostel is 48000" in first.text

    changed = extract_page(
        "https://example.edu/fees",
        b"<html><body><main><h1>Fees</h1><p>Hostel is 52000</p></main></body></html>",
    )
    assert changed.text_hash != first.text_hash


def test_selector_wins_over_heuristics() -> None:
    data = (
        b"<html><body><main><p>default text</p></main>"
        b"<div id=\"extra\"><p>selected text</p></div></body></html>"
    )
    page = extract_page("https://example.edu/", data, "#extra")
    assert "selected text" in page.text
    assert "default text" not in page.text


async def test_robots_disallow_is_a_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        return httpx.Response(200, text=html_page("Page", "body"))

    fake = FakeTime()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fetcher = HttpFetcher(client=client, clock=fake.clock, sleep=fake.sleep)
        assert await fetcher.allowed("https://blocked.test/page") is False
        with pytest.raises(CrawlError, match="robots.txt"):
            await crawl_site(
                CrawlSettings(start=["https://blocked.test/"]), fetcher
            )


async def test_robots_404_allows_and_blocked_pages_fail_clearly() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(403, text="go away")

    fake = FakeTime()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fetcher = HttpFetcher(client=client, clock=fake.clock, sleep=fake.sleep)
        assert await fetcher.allowed("https://blocked.test/page") is True
        with pytest.raises(CrawlError, match="HTTP 403"):
            await crawl_site(
                CrawlSettings(start=["https://blocked.test/"]), fetcher
            )


async def test_rate_limit_is_one_request_per_second_per_host() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, text=html_page("Page", "body"))

    fake = FakeTime()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fetcher = HttpFetcher(client=client, clock=fake.clock, sleep=fake.sleep)
        assert await fetcher.allowed("https://slow.test/") is True
        await fetcher.get("https://slow.test/a")
        await fetcher.get("https://slow.test/b")
        await fetcher.get("https://other.test/a")
        assert fake.sleeps == [1.0, 1.0]


async def test_start_redirect_follows_the_final_host() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.host == "example.edu" and request.url.path == "/":
            return httpx.Response(
                301, headers={"location": "https://www.example.edu/"}
            )
        if request.url.host == "www.example.edu" and request.url.path == "/":
            return httpx.Response(
                200,
                text=html_page("Home", "home", ["/a"]),
                headers={"content-type": "text/html"},
            )
        if request.url.host == "www.example.edu" and request.url.path == "/a":
            return httpx.Response(
                200,
                text=html_page("A", "alpha"),
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404)

    fake = FakeTime()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=True
    ) as client:
        fetcher = HttpFetcher(client=client, clock=fake.clock, sleep=fake.sleep)
        result = await crawl_site(
            CrawlSettings(start=["https://example.edu/"], max_depth=1), fetcher
        )

    assert [page.url for page in result.pages] == [
        "https://example.edu/",
        "https://www.example.edu/a",
    ]


async def test_page_cap_hard_fails() -> None:
    links = [f"/p{i}" for i in range(5)]
    pages = {"https://cap.test/": html_page("Home", "home", links)}
    for i in range(5):
        pages[f"https://cap.test/p{i}"] = html_page(f"P{i}", f"body {i}")

    settings = CrawlSettings(start=["https://cap.test/"], max_pages=3)
    with pytest.raises(CrawlError, match="page cap"):
        await crawl_site(settings, FakeFetcher(pages))


async def test_allow_deny_and_depth_filter_links() -> None:
    pages = {
        "https://filter.test/": html_page(
            "Home", "home", ["/admissions/one", "/login", "/other"]
        ),
        "https://filter.test/admissions/one": html_page(
            "One", "one", ["/admissions/two"]
        ),
        "https://filter.test/admissions/two": html_page("Two", "two"),
        "https://filter.test/login": html_page("Login", "login"),
        "https://filter.test/other": html_page("Other", "other"),
    }
    settings = CrawlSettings(
        start=["https://filter.test/"],
        allow=["/admissions/.*"],
        deny=["/login"],
        max_depth=1,
    )
    result = await crawl_site(settings, FakeFetcher(pages))
    assert [page.url for page in result.pages] == [
        "https://filter.test/",
        "https://filter.test/admissions/one",
    ]


async def test_crawl_collects_soft_errors() -> None:
    pages = {
        "https://soft.test/": html_page(
            "Home", "home", ["/missing", "/text"]
        ),
        "https://soft.test/text": "plain text",
    }

    class Fetcher(FakeFetcher):
        async def get(self, url: str) -> httpx.Response:
            self.requested.append(url)
            if url.endswith("/text"):
                return httpx.Response(
                    200, text="plain", headers={"content-type": "text/plain"}
                )
            if url.endswith("/missing"):
                return httpx.Response(404)
            return httpx.Response(
                200,
                text=self.pages[url],
                headers={"content-type": "text/html"},
            )

    result = await crawl_site(
        CrawlSettings(start=["https://soft.test/"], max_depth=1), Fetcher(pages)
    )
    assert len(result.pages) == 1
    assert any("HTTP 404" in error for error in result.errors)
    assert any("content-type text/plain" in error for error in result.errors)


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass


def serve_site(root: Path) -> tuple[http.server.ThreadingHTTPServer, str]:
    handler = functools.partial(QuietHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


async def _crawl(pool: asyncpg.Pool, cfg: Config, source_id: Any):
    fake = FakeTime()
    fetcher = HttpFetcher(clock=fake.clock, sleep=fake.sleep)
    try:
        return await crawl_source(pool, cfg, source_id, fetcher=fetcher)
    finally:
        await fetcher.aclose()


async def _create_source(
    pool: asyncpg.Pool, name: str, config: dict[str, Any]
) -> Any:
    return await pool.fetchval(
        "insert into sources (kind, name, config) values ('crawl', $1, $2::jsonb) "
        "returning id",
        name,
        json.dumps(config),
    )


async def _cleanup(pool: asyncpg.Pool, source_id: Any) -> None:
    await pool.execute("delete from documents where source_id = $1", source_id)
    await pool.execute("delete from sources where id = $1", source_id)


@pytest.fixture
async def pool():
    try:
        pool = await connect(DATABASE_URL)
    except (OSError, asyncpg.PostgresError):
        pytest.skip("local blooai Postgres is not running")
    await migrate(pool)
    try:
        yield pool
    finally:
        await pool.close()


async def test_local_site_diff_three_pages(tmp_path: Path, pool: asyncpg.Pool) -> None:
    root = tmp_path / "site"
    root.mkdir()
    (root / "robots.txt").write_text(
        "User-agent: *\nAllow: /\n", encoding="utf-8"
    )
    (root / "index.html").write_text(
        html_page("Home", "home", ["/a.html", "/b.html"]), encoding="utf-8"
    )
    (root / "a.html").write_text(html_page("A", "alpha"), encoding="utf-8")
    (root / "b.html").write_text(html_page("B", "beta"), encoding="utf-8")

    server, base = serve_site(root)
    cfg = Config(data_dir=tmp_path / "data", content_dir=tmp_path / "content")
    source_id = None
    try:
        source_id = await _create_source(
            pool,
            f"test-three-{uuid4()}",
            {"start": [base + "/"], "max_depth": 1, "max_pages": 10},
        )

        first = await _crawl(pool, cfg, source_id)
        assert (first.new, first.changed, first.unchanged, first.removed) == (
            3,
            0,
            0,
            0,
        )
        assert first.queued == 3
        live = await pool.fetchval(
            "select count(*) from documents "
            "where source_id = $1 and status <> 'archived'",
            source_id,
        )
        assert live == 3

        second = await _crawl(pool, cfg, source_id)
        assert (second.new, second.changed, second.unchanged, second.removed) == (
            0,
            0,
            3,
            0,
        )

        (root / "a.html").write_text(
            html_page("A", "alpha changed"), encoding="utf-8"
        )
        third = await _crawl(pool, cfg, source_id)
        assert (third.new, third.changed, third.unchanged, third.removed) == (
            0,
            1,
            2,
            0,
        )
        live_a = await pool.fetchrow(
            "select version from documents where source_id = $1 "
            "and canonical_url = $2 and status <> 'archived'",
            source_id,
            base + "/a.html",
        )
        assert live_a["version"] == 2
        archived_a = await pool.fetchval(
            "select count(*) from documents where source_id = $1 "
            "and canonical_url = $2 and status = 'archived'",
            source_id,
            base + "/a.html",
        )
        assert archived_a == 1

        (root / "b.html").unlink()
        fourth = await _crawl(pool, cfg, source_id)
        assert (fourth.new, fourth.changed, fourth.unchanged, fourth.removed) == (
            0,
            0,
            2,
            1,
        )
        archived_b = await pool.fetchval(
            "select count(*) from documents where source_id = $1 "
            "and canonical_url = $2 and status = 'archived'",
            source_id,
            base + "/b.html",
        )
        assert archived_b == 1
    finally:
        server.shutdown()
        server.server_close()
        if source_id is not None:
            await _cleanup(pool, source_id)


async def test_identical_text_on_two_urls_is_two_documents(
    tmp_path: Path, pool: asyncpg.Pool
) -> None:
    root = tmp_path / "site-dup"
    root.mkdir()
    (root / "robots.txt").write_text(
        "User-agent: *\nAllow: /\n", encoding="utf-8"
    )
    (root / "index.html").write_text(
        html_page("Home", "home", ["/one.html", "/two.html"]), encoding="utf-8"
    )
    body = "the same paragraph on both pages"
    (root / "one.html").write_text(html_page("Same", body), encoding="utf-8")
    (root / "two.html").write_text(html_page("Same", body), encoding="utf-8")

    server, base = serve_site(root)
    cfg = Config(data_dir=tmp_path / "data", content_dir=tmp_path / "content")
    source_id = None
    try:
        source_id = await _create_source(
            pool,
            f"test-dup-{uuid4()}",
            {"start": [base + "/"], "max_depth": 1, "max_pages": 10},
        )
        report = await _crawl(pool, cfg, source_id)
        assert (report.new, report.changed, report.unchanged, report.removed) == (
            3,
            0,
            0,
            0,
        )
        rows = await pool.fetch(
            "select canonical_url, file_hash, file_path from documents "
            "where source_id = $1 and status <> 'archived' order by canonical_url",
            source_id,
        )
        assert len(rows) == 3
        by_url = {row["canonical_url"]: row for row in rows}
        one = by_url[base + "/one.html"]
        two = by_url[base + "/two.html"]
        assert one["file_hash"] == two["file_hash"]
        assert one["file_path"] == two["file_path"]
    finally:
        server.shutdown()
        server.server_close()
        if source_id is not None:
            await _cleanup(pool, source_id)


async def test_local_site_twenty_page_acceptance(
    tmp_path: Path, pool: asyncpg.Pool
) -> None:
    root = tmp_path / "site20"
    root.mkdir()
    (root / "robots.txt").write_text(
        "User-agent: *\nAllow: /\n", encoding="utf-8"
    )
    links = [f"/page{i}.html" for i in range(1, 20)]
    (root / "index.html").write_text(
        html_page("Home", "home", links), encoding="utf-8"
    )
    for i in range(1, 20):
        (root / f"page{i}.html").write_text(
            html_page(f"Page {i}", f"body number {i}"), encoding="utf-8"
        )

    server, base = serve_site(root)
    cfg = Config(data_dir=tmp_path / "data", content_dir=tmp_path / "content")
    source_id = None
    try:
        source_id = await _create_source(
            pool,
            f"test-twenty-{uuid4()}",
            {"start": [base + "/"], "max_depth": 1, "max_pages": 25},
        )

        first = await _crawl(pool, cfg, source_id)
        assert (first.new, first.changed, first.unchanged, first.removed) == (
            20,
            0,
            0,
            0,
        )

        second = await _crawl(pool, cfg, source_id)
        assert (second.new, second.changed, second.unchanged, second.removed) == (
            0,
            0,
            20,
            0,
        )

        (root / "page5.html").write_text(
            html_page("Page 5", "body number five edited"), encoding="utf-8"
        )
        third = await _crawl(pool, cfg, source_id)
        assert (third.new, third.changed, third.unchanged, third.removed) == (
            0,
            1,
            19,
            0,
        )
        live = await pool.fetchrow(
            "select version from documents where source_id = $1 "
            "and canonical_url = $2 and status <> 'archived'",
            source_id,
            base + "/page5.html",
        )
        assert live["version"] == 2

        (root / "page7.html").unlink()
        fourth = await _crawl(pool, cfg, source_id)
        assert (fourth.new, fourth.changed, fourth.unchanged, fourth.removed) == (
            0,
            0,
            19,
            1,
        )
        archived = await pool.fetchval(
            "select count(*) from documents where source_id = $1 "
            "and canonical_url = $2 and status = 'archived'",
            source_id,
            base + "/page7.html",
        )
        assert archived == 1
    finally:
        server.shutdown()
        server.server_close()
        if source_id is not None:
            await _cleanup(pool, source_id)
