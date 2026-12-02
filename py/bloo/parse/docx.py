"""DOCX: paragraphs with Heading1..6 styles become headings, tables become rows."""

from __future__ import annotations

import io

from docx import Document as open_docx

from bloo.parse.blocks import Block, ParsedDoc


def _para_text(paragraph) -> str:
    text = "".join(run.text for run in paragraph.runs)
    return " ".join(text.split())


def _heading_level(paragraph) -> int | None:
    try:
        style = (paragraph.style.name or "").strip().lower()
    except Exception:
        return None
    if style == "title":
        return 1
    compact = style.replace(" ", "")
    if compact.startswith("heading"):
        rest = compact[len("heading") :].strip()
        try:
            return max(1, min(6, int(rest)))
        except ValueError:
            return None
    return None


def parse_docx(data: bytes) -> ParsedDoc:
    document = open_docx(io.BytesIO(data))
    blocks: list[Block] = []

    for paragraph in document.paragraphs:
        text = _para_text(paragraph)
        if not text:
            continue
        level = _heading_level(paragraph)
        blocks.append(Block.heading(level, text, 1) if level else Block.para(text, 1))

    for table in document.tables:
        rows: list[str] = []
        for row in table.rows:
            cells: list[str] = []
            for cell in row.cells:
                text = " ".join(p.text.strip() for p in cell.paragraphs if p.text.strip())
                cells.append(text.strip())
            if cells:
                rows.append(" | ".join(cells))
        if rows:
            blocks.append(Block.table("\n".join(rows), 1))

    return ParsedDoc(blocks=blocks, page_count=1)
