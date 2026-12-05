"""HTML: prefers <article> / <main>, drops navigation chrome."""

from __future__ import annotations

from bs4 import BeautifulSoup, Tag

from bloo.parse.blocks import Block, ParsedDoc

_BOILERPLATE = {"nav", "footer", "aside", "script", "style", "noscript"}
_SELECT = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "table"]


def collapse(text: str) -> str:
    return " ".join(text.split())


def _in_boilerplate(el: Tag) -> bool:
    parent = el.parent
    while parent is not None:
        if isinstance(parent, Tag) and parent.name in _BOILERPLATE:
            return True
        parent = parent.parent
    return False


def _table_text(table: Tag) -> str | None:
    rows: list[str] = []
    for tr in table.find_all("tr"):
        cells = [collapse(c.get_text()) for c in tr.find_all(["th", "td"])]
        if cells:
            rows.append(" | ".join(cells))
    return "\n".join(rows) if rows else None


def content_root(soup: BeautifulSoup, selector: str | None = None) -> Tag:
    """Pick the element that holds the readable content.

    A configured selector wins when it matches; otherwise the usual
    article/main/body heuristic applies. Falling back instead of failing keeps a
    stale selector from breaking a whole crawl.
    """

    if selector:
        selected = soup.select_one(selector)
        if selected is not None:
            return selected
    return soup.find(["article", "main"]) or soup.body or soup


def parse_html(data: bytes, selector: str | None = None) -> ParsedDoc:
    soup = BeautifulSoup(data.decode("utf-8", errors="replace").lstrip("\ufeff"), "lxml")
    root = content_root(soup, selector)

    title_tag = soup.find("title")
    title = collapse(title_tag.get_text()) if title_tag else None
    title = title or None

    blocks: list[Block] = []
    for el in root.find_all(_SELECT):
        if _in_boilerplate(el):
            continue
        tag = el.name
        if tag == "table":
            text = _table_text(el)
            if text:
                blocks.append(Block.table(text, 1))
        elif tag and len(tag) == 2 and tag.startswith("h") and tag[1].isdigit():
            level = max(1, min(6, int(tag[1])))
            text = collapse(el.get_text())
            if text:
                blocks.append(Block.heading(level, text, 1))
        else:
            text = collapse(el.get_text())
            if text:
                kind = "list" if tag == "li" else "para"
                blocks.append(Block(kind, text, 1))

    return ParsedDoc(blocks=blocks, page_count=1, title=title)
