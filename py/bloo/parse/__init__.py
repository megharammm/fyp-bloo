"""Document parsing dispatch.

Every format reduces to an ordered list of page-aware blocks, so the chunker
never needs to know where the text came from.
"""

from __future__ import annotations

from bloo.parse.blocks import Block, Format, ParsedDoc
from bloo.parse.docx import parse_docx
from bloo.parse.html import parse_html
from bloo.parse.md import parse_markdown
from bloo.parse.pdf import parse_pdf
from bloo.parse.text import parse_text

__all__ = [
    "Block",
    "Format",
    "ParsedDoc",
    "parse",
]


def parse(data: bytes, fmt: str) -> ParsedDoc:
    if not data:
        raise ValueError("refusing to parse an empty document")
    match fmt:
        case Format.PDF:
            doc = parse_pdf(data)
        case Format.DOCX:
            doc = parse_docx(data)
        case Format.HTML:
            doc = parse_html(data)
        case Format.MARKDOWN:
            doc = parse_markdown(data)
        case Format.TEXT:
            doc = parse_text(data)
        case _:
            raise ValueError(f"unsupported format {fmt!r}")
    return doc.prune_empty()
