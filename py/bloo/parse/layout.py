"""Layout reconstruction from positioned text runs.

Direct port of `crates/bloo-parse/src/layout.rs`: lines, column gutters,
heading sizes, paragraph merging and table detection. Kept pure so the
heuristics are testable without PDFium.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from bloo.parse.blocks import Block


@dataclass(slots=True)
class TextRun:
    text: str
    x: float
    y: float
    width: float
    size: float
    bold: bool = False
    page: int = 1

    @property
    def x1(self) -> float:
        return self.x + self.width


def text_run(
    text: str,
    x: float,
    y: float,
    size: float,
    page: int,
    *,
    width: float | None = None,
    bold: bool = False,
) -> TextRun:
    if width is None:
        width = len(text) * size * 0.5
    return TextRun(text=text, x=x, y=y, width=width, size=size, bold=bold, page=page)


@dataclass(slots=True)
class Line:
    text: str
    cells: list[str]
    x0: float
    x1: float
    y: float
    size: float
    bold: bool
    page: int

    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y, self.x1, self.y + self.size)


def _round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


def collapse_spaces(text: str) -> str:
    out: list[str] = []
    prev_space = False
    for ch in text:
        if ch.isspace():
            if not prev_space and out:
                out.append(" ")
            prev_space = True
        else:
            out.append(ch)
            prev_space = False
    return "".join(out).strip()


def build_blocks(runs: list[TextRun]) -> list[Block]:
    pages = sorted({r.page for r in runs})
    blocks: list[Block] = []

    for page in pages:
        page_runs = [r for r in runs if r.page == page]

        # A table is a property of the whole page: never split it into columns.
        whole_page = _build_lines(page_runs)
        if _looks_like_table(whole_page):
            blocks.extend(_lines_to_blocks(whole_page))
            continue

        for column in _split_columns(page_runs):
            lines = _build_lines(column)
            blocks.extend(_lines_to_blocks(lines))

    return blocks


def _looks_like_table(lines: list[Line]) -> bool:
    return any(
        len(lines[i].cells) >= 3 and len(lines[i + 1].cells) >= 3
        for i in range(len(lines) - 1)
    )


def _split_columns(runs: list[TextRun]) -> list[list[TextRun]]:
    if len(runs) < 8:
        return [runs]

    spans = sorted((r.x, r.x1) for r in runs)
    min_x = spans[0][0]
    max_x = max(s[1] for s in spans)
    content_width = max(max_x - min_x, 1.0)

    max_right = spans[0][1]
    best: tuple[float, float] | None = None
    for start, end in spans[1:]:
        gap = start - max_right
        if gap > 28.0 and gap > content_width * 0.12 and (best is None or gap > best[0]):
            best = (gap, (max_right + start) / 2.0)
        if end > max_right:
            max_right = end

    if best is None:
        return [runs]

    split_at = best[1]
    left = [r for r in runs if r.x < split_at]
    right = [r for r in runs if r.x >= split_at]
    min_each = int(len(runs) * 0.2)
    if len(left) < min_each or len(right) < min_each:
        return [runs]
    return [left, right]


def _build_lines(runs: list[TextRun]) -> list[Line]:
    ordered = sorted(runs, key=lambda r: (-r.y, r.x))
    lines: list[Line] = []
    current: list[TextRun] = []
    current_y = float("-inf")

    for run in ordered:
        tolerance = max(run.size, 8.0) * 0.55
        if current and abs(current_y - run.y) > tolerance:
            lines.append(_merge_line(current))
            current = []
        if not current:
            current_y = run.y
        current.append(run)

    if current:
        lines.append(_merge_line(current))
    return lines


def _merge_line(runs: list[TextRun]) -> Line:
    runs = sorted(runs, key=lambda r: r.x)

    text = ""
    cells: list[str] = []
    cell = ""
    prev_end: float | None = None
    weighted_size = 0.0
    chars = 0
    bold_chars = 0

    for run in runs:
        t = run.text.strip()
        if not t:
            continue
        gap = run.x - prev_end if prev_end is not None else 0.0
        space = " " if prev_end is not None and gap > max(run.size * 0.10, 0.6) else ""

        if prev_end is not None and gap > run.size * 1.6:
            if cell.strip():
                cells.append(cell.strip())
            cell = ""

        text += space + t
        if cell:
            cell += " "
        cell += t

        n = len(t)
        weighted_size += run.size * n
        chars += n
        if run.bold:
            bold_chars += n
        prev_end = run.x1

    if cell.strip():
        cells.append(cell.strip())

    size = weighted_size / chars if chars else 10.0
    x0 = min((r.x for r in runs), default=0.0)
    x1 = max((r.x1 for r in runs), default=0.0)
    page = runs[0].page if runs else 1

    return Line(
        text=collapse_spaces(text),
        cells=cells,
        x0=x0,
        x1=x1,
        y=runs[0].y if runs else 0.0,
        size=size,
        bold=chars > 0 and bold_chars * 2 >= chars,
        page=page,
    )


def _body_size(lines: list[Line]) -> float:
    buckets: list[tuple[int, int]] = []
    for line in lines:
        key = _round_half_up(line.size * 2.0)
        n = len(line.text)
        for index, (bucket_key, count) in enumerate(buckets):
            if bucket_key == key:
                buckets[index] = (bucket_key, count + n)
                break
        else:
            buckets.append((key, n))
    if not buckets:
        return 10.0
    key, _ = max(buckets, key=lambda item: item[1])
    return key / 2.0


def _lines_to_blocks(lines: list[Line]) -> list[Block]:
    if not lines:
        return []

    body = _body_size(lines)
    blocks: list[Block] = []
    para = ""
    para_bbox: tuple[float, float, float, float] | None = None
    para_page = lines[0].page
    prev: Line | None = None

    def flush_para() -> None:
        nonlocal para, para_bbox
        text = collapse_spaces(para)
        if text:
            block = Block.para(text, para_page)
            block.bbox = para_bbox
            blocks.append(block)
        para = ""
        para_bbox = None

    i = 0
    while i < len(lines):
        line = lines[i]

        if len(line.cells) >= 3:
            j = i
            rows: list[str] = []
            while j < len(lines) and len(lines[j].cells) >= 3:
                rows.append(" | ".join(lines[j].cells))
                j += 1
            if len(rows) >= 2:
                flush_para()
                block = Block.table("\n".join(rows), line.page)
                block.bbox = line.bbox()
                blocks.append(block)
                prev = lines[j - 1]
                i = j
                continue

        is_h1 = line.size >= body * 1.18
        is_h2 = not is_h1 and line.size >= body * 1.06 and line.bold
        is_h3 = not is_h1 and not is_h2 and line.bold and len(line.text) <= 80

        if is_h1 or is_h2 or is_h3:
            flush_para()
            level = 1 if is_h1 else (2 if is_h2 else 3)
            block = Block.heading(level, line.text, line.page)
            block.bbox = line.bbox()
            blocks.append(block)
            prev = line
            i += 1
            continue

        continues = (
            prev is not None
            and abs(prev.y - line.y) <= prev.size * 1.9
            and abs(line.size - body) <= body * 0.08
        )

        if continues:
            if para and not para.endswith("-"):
                para += " "
            if para.endswith("-"):
                para = para[:-1]
            para += line.text
            if para_bbox is not None:
                x0, y0, x1, y1 = para_bbox
                para_bbox = (
                    min(x0, line.x0),
                    min(y0, line.y),
                    max(x1, line.x1),
                    max(y1, line.y + line.size),
                )
        else:
            flush_para()
            para_page = line.page
            para = line.text
            para_bbox = line.bbox()

        prev = line
        i += 1

    flush_para()
    return blocks
