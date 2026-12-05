"""Page-aware blocks shared by every parser.

A block is a heading (with a 1-based level), a paragraph, a table row group, or a
list item. Every parser emits this same shape, so chunking is format-blind.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class Block:
    kind: str  # "heading" | "para" | "table" | "list"
    text: str
    page: int = 1
    level: int = 0
    bbox: tuple[float, float, float, float] | None = None

    @classmethod
    def heading(cls, level: int, text: str, page: int = 1) -> Block:
        return cls("heading", text, page, level)

    @classmethod
    def para(cls, text: str, page: int = 1) -> Block:
        return cls("para", text, page)

    @classmethod
    def table(cls, text: str, page: int = 1) -> Block:
        return cls("table", text, page)

    @classmethod
    def list_item(cls, text: str, page: int = 1) -> Block:
        return cls("list", text, page)


@dataclass(slots=True)
class ParsedDoc:
    blocks: list[Block] = field(default_factory=list)
    page_count: int = 0
    title: str | None = None

    def text(self) -> str:
        return "\n".join(b.text for b in self.blocks)

    def prune_empty(self) -> ParsedDoc:
        self.blocks = [b for b in self.blocks if any(c.isalnum() for c in b.text)]
        return self


class Format:
    PDF = "pdf"
    DOCX = "docx"
    HTML = "html"
    MARKDOWN = "md"
    TEXT = "txt"

    @staticmethod
    def from_hint(hint: str) -> str | None:
        h = hint.strip().lstrip(".").lower()
        return {
            "pdf": Format.PDF,
            "docx": Format.DOCX,
            "html": Format.HTML,
            "htm": Format.HTML,
            "md": Format.MARKDOWN,
            "markdown": Format.MARKDOWN,
            "txt": Format.TEXT,
            "text": Format.TEXT,
        }.get(h)

    @staticmethod
    def from_mime(mime: str) -> str | None:
        m = mime.split(";", 1)[0].strip().lower()
        return {
            "application/pdf": Format.PDF,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": Format.DOCX,
            "text/html": Format.HTML,
            "application/xhtml+xml": Format.HTML,
            "text/markdown": Format.MARKDOWN,
            "text/plain": Format.TEXT,
        }.get(m)
