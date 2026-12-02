"""Markdown: headings, paragraphs, list items and pipe tables.

Uses the markdown-it token stream so behaviour tracks `pulldown-cmark` in the
Rust implementation rather than a regex approximation.
"""

from __future__ import annotations

from markdown_it import MarkdownIt

from bloo.parse.blocks import Block, ParsedDoc

_MD = MarkdownIt("commonmark").enable("table").enable("strikethrough")


def _push(blocks: list[Block], kind: str | None, level: int, buf: str) -> None:
    text = " ".join(buf.split())
    if kind and text:
        blocks.append(Block(kind, text, 1, level))


def _inline_text(token) -> str:
    """Plain text of an inline token, with emphasis markers removed.

    pulldown-cmark emits `Text` events, so `**bold**` loses its markers. The
    markdown-it inline token keeps them in `.content`; walking its children
    reproduces the Rust parser exactly.
    """
    parts: list[str] = []
    for child in token.children or []:
        if child.type in ("text", "code_inline"):
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
    return "".join(parts)


def parse_markdown(data: bytes) -> ParsedDoc:
    source = data.decode("utf-8", errors="replace").lstrip("\ufeff")
    tokens = _MD.parse(source)

    blocks: list[Block] = []
    buf = ""
    kind: str | None = None
    level = 0

    in_table = False
    in_item = False
    rows: list[str] = []
    row: list[str] = []
    cell = ""

    for token in tokens:
        ttype = token.type
        if ttype == "table_open":
            in_table = True
            rows = []
        elif ttype == "table_close":
            in_table = False
            text = "\n".join(rows)
            if text.strip():
                blocks.append(Block.table(text, 1))
        elif ttype in ("tr_open",):
            row = []
        elif ttype in ("th_open", "td_open"):
            cell = ""
        elif ttype in ("th_close", "td_close"):
            row.append(cell.strip())
        elif ttype == "tr_close":
            if row:
                rows.append(" | ".join(row))
                row = []
        elif ttype == "heading_open":
            buf = ""
            level = int(token.tag[1:])
            kind = "heading"
        elif ttype == "heading_close":
            _push(blocks, kind, level, buf)
            kind = None
        elif ttype == "paragraph_open":
            # markdown-it wraps even tight list items in a hidden paragraph;
            # pulldown-cmark (the Rust oracle) does not, so keep the list kind.
            if token.hidden and in_item:
                continue
            if not in_table:
                buf = ""
                kind = "para"
        elif ttype == "paragraph_close":
            if token.hidden and in_item:
                continue
            if not in_table:
                _push(blocks, kind, 0, buf)
                kind = None
        elif ttype == "list_item_open":
            in_item = True
            buf = ""
            kind = "list"
        elif ttype == "list_item_close":
            _push(blocks, kind, 0, buf)
            kind = None
            in_item = False
        elif ttype in ("fence", "code_block"):
            buf = token.content
            _push(blocks, "para", 0, buf)
            kind = None
        elif ttype == "inline":
            text = _inline_text(token)
            if in_table:
                cell += text
            else:
                buf += text
        elif ttype in ("softbreak", "hardbreak"):
            if in_table:
                cell += " "
            else:
                buf += " "

    return ParsedDoc(blocks=blocks, page_count=1)
