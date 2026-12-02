"""Plain text: blank lines separate paragraphs, everything else is one flow."""

from __future__ import annotations

from bloo.parse.blocks import Block, ParsedDoc


def collapse(text: str) -> str:
    return " ".join(text.split())


def parse_text(data: bytes) -> ParsedDoc:
    raw = (
        data.decode("utf-8", errors="replace")
        .lstrip("\ufeff")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    blocks = [Block.para(text, 1) for chunk in raw.split("\n\n") if (text := collapse(chunk))]
    return ParsedDoc(blocks=blocks, page_count=1)
