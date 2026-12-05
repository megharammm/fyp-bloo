"""Heading-aware chunking.

Rules that protect retrieval quality:
* every chunk carries its breadcrumb (`Fees > Hostel > Refund policy`)
* tables are never cut mid-row; a long table repeats its header row
* chunks target ~450 tokens with 60-token overlap, hard cap 600
* headings are never emitted as their own chunk
"""

from __future__ import annotations

from dataclasses import dataclass

from bloo.parse import Block

MAX_TOKENS = 600
TARGET_TOKENS = 450
OVERLAP_TOKENS = 60


def estimate_tokens(text: str) -> int:
    """`chars / 4`, rounded up. Same approximation as the Rust chunker."""
    return (len(text) + 3) // 4


@dataclass(slots=True)
class Chunk:
    text: str
    section_path: str
    page_from: int | None
    page_to: int | None
    chunk_type: str
    token_count: int


@dataclass(slots=True)
class ChunkOptions:
    max_tokens: int = MAX_TOKENS
    target_tokens: int = TARGET_TOKENS
    overlap_tokens: int = OVERLAP_TOKENS


class _Builder:
    def __init__(self, opts: ChunkOptions) -> None:
        self.opts = opts
        self.breadcrumb = ""
        self.buffer = ""
        self.page_from: int | None = None
        self.page_to: int | None = None
        self.kind = "prose"
        self.out: list[Chunk] = []

    def flush(self) -> None:
        body = self.buffer.strip()
        if not body:
            return
        text = body if not self.breadcrumb else f"{self.breadcrumb}\n\n{body}"
        self.out.append(
            Chunk(
                text=text,
                section_path=self.breadcrumb,
                page_from=self.page_from,
                page_to=self.page_to,
                chunk_type=self.kind,
                token_count=estimate_tokens(text),
            )
        )
        self.buffer = ""
        self.page_from = None
        self.page_to = None

    def note_page(self, page: int) -> None:
        if page == 0:
            return
        self.page_from = page if self.page_from is None else min(self.page_from, page)
        self.page_to = page if self.page_to is None else max(self.page_to, page)

    def reserved(self) -> int:
        return estimate_tokens(self.breadcrumb) + 2

    def body_cap(self) -> int:
        return max(self.opts.max_tokens - self.reserved(), 64)

    def tail(self) -> str:
        if self.opts.overlap_tokens == 0 or not self.buffer:
            return ""
        keep = self.opts.overlap_tokens * 4
        chars = self.buffer
        if len(chars) <= keep:
            return self.buffer
        tail = chars[-keep:]
        index = tail.find(" ")
        if index >= 0 and index + 1 < len(tail):
            return tail[index + 1 :]
        return tail


def chunk_blocks(blocks: list[Block], opts: ChunkOptions | None = None) -> list[Chunk]:
    opts = opts or ChunkOptions()
    builder = _Builder(opts)
    stack: list[tuple[int, str]] = []

    for block in blocks:
        if block.kind == "heading":
            builder.flush()
            stack = [(level, text) for level, text in stack if level < block.level]
            stack.append((block.level, block.text.strip()))
            builder.breadcrumb = " > ".join(text for _, text in stack)
        elif block.kind == "table":
            builder.flush()
            builder.kind = "table"
            _push_table(builder, block)
            builder.kind = "prose"
        else:
            builder.kind = "prose"
            builder.note_page(block.page)
            for sentence in _sentences(block.text):
                _push_sentence(builder, sentence)

    builder.flush()
    return builder.out


def _push_sentence(builder: _Builder, sentence: str) -> None:
    body_cap = builder.body_cap()
    target = max(builder.opts.target_tokens - builder.reserved(), 64)

    if (
        builder.buffer
        and estimate_tokens(builder.buffer) + estimate_tokens(sentence) > target
    ):
        tail = builder.tail()
        builder.flush()
        builder.buffer = tail

    room = max(body_cap - estimate_tokens(builder.buffer), 32)
    if estimate_tokens(sentence) > room:
        tail = builder.tail()
        builder.flush()
        builder.buffer = tail

        room = max(body_cap - estimate_tokens(builder.buffer), 32)
        for piece in _hard_split(sentence, room):
            if builder.buffer:
                builder.buffer += " "
            builder.buffer += piece
            builder.flush()
    else:
        if builder.buffer:
            builder.buffer += " "
        builder.buffer += sentence


def _push_table(builder: _Builder, block: Block) -> None:
    rows = [row for row in block.text.splitlines() if row.strip()]
    if not rows:
        return

    cap = builder.body_cap()
    whole = sum(estimate_tokens(row) for row in rows)
    builder.note_page(block.page)

    if whole <= cap or len(rows) == 1:
        builder.buffer = "\n".join(rows)
        builder.flush()
        return

    header = rows[0]
    group = header
    for row in rows[1:]:
        projected = estimate_tokens(group) + estimate_tokens(row)
        if projected > cap and len(group.splitlines()) > 1:
            builder.buffer = group
            builder.flush()
            group = header
        group += "\n" + row

    if group:
        builder.buffer = group
        builder.flush()


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    current = ""
    for char in text:
        if char == "\n":
            if current.strip():
                out.append(current.strip())
            current = ""
            continue
        current += char
        if char in ".!?":
            if current.strip():
                out.append(current.strip())
            current = ""
    if current.strip():
        out.append(current.strip())
    return out


def _hard_split(text: str, max_tokens: int) -> list[str]:
    out: list[str] = []
    current = ""
    for word in text.split():
        projected = estimate_tokens(current) + estimate_tokens(word) + 1
        if projected > max_tokens and current:
            out.append(current)
            current = ""
        if current:
            current += " "
        current += word
    if current:
        out.append(current)
    return out
