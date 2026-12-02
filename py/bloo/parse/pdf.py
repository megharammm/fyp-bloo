"""PDF: glyphs with coordinates collapsed into words, then layout reconstruction.

pypdfium2 wraps the same PDFium C++ library as `pdfium-render`, so the source of
truth for text and positions is identical. One document handle per call; the
library itself is process-wide inside pypdfium2.
"""

from __future__ import annotations

import threading

import pypdfium2 as pdfium

from bloo.parse.blocks import ParsedDoc
from bloo.parse.layout import build_blocks, text_run

_LOCK = threading.Lock()


def _font_size(textpage, index: int, box: tuple[float, float, float, float]) -> float:
    """Prefer PDFium's font size; fall back to the glyph box height."""
    try:
        raw = pdfium.raw
        size = raw.FPDFText_GetFontSize(textpage.raw, index)
        if size and size > 0:
            return float(size)
    except Exception:
        pass
    left, bottom, right, top = box
    return max(float(top - bottom), 1.0)


def _is_bold(textpage, index: int) -> bool:
    try:
        weight = pdfium.raw.FPDFText_GetFontWeight(textpage.raw, index)
        return int(weight) >= 600
    except Exception:
        return False


def _flush_word(
    word: str,
    x0: float,
    x1: float,
    y: float,
    size: float,
    bold: bool,
    page: int,
    runs: list,
) -> None:
    text = word.strip()
    if text:
        runs.append(
            text_run(
                text,
                x0,
                y,
                size,
                page,
                width=max(x1 - x0, 0.0),
                bold=bold,
            )
        )


def parse_pdf(data: bytes) -> ParsedDoc:
    with _LOCK:
        document = pdfium.PdfDocument(data)
        page_count = len(document)
        runs = []

        try:
            for page_index in range(page_count):
                page = document[page_index]
                textpage = page.get_textpage()
                page_number = page_index + 1
                count = textpage.count_chars()

                word = ""
                word_x0 = 0.0
                word_x1 = 0.0
                word_y = 0.0
                word_size = 10.0
                word_bold = False
                prev_right: float | None = None

                for index in range(count):
                    try:
                        char = textpage.get_text_range(index, 1) or " "
                    except Exception:
                        char = " "
                    try:
                        box = textpage.get_charbox(index)
                    except Exception:
                        box = (0.0, 0.0, 0.0, 0.0)

                    left, bottom, right, top = (float(v) for v in box)
                    size = _font_size(textpage, index, (left, bottom, right, top))
                    gap = left - prev_right if prev_right is not None else 0.0
                    is_space = char.isspace()
                    wide = prev_right is not None and gap > size * 0.6

                    if (is_space or wide) and word:
                        _flush_word(
                            word,
                            word_x0,
                            word_x1,
                            word_y,
                            word_size,
                            word_bold,
                            page_number,
                            runs,
                        )
                        word = ""
                        word_bold = False

                    prev_right = right
                    if is_space:
                        continue

                    if not word:
                        word_x0 = left
                        word_y = bottom
                        word_size = size
                        word_bold = _is_bold(textpage, index)
                        word_x1 = right
                    else:
                        word_x1 = right
                        word_bold = word_bold and _is_bold(textpage, index)

                    word += char

                _flush_word(
                    word,
                    word_x0,
                    word_x1,
                    word_y,
                    word_size,
                    word_bold,
                    page_number,
                    runs,
                )
                textpage.close()
                page.close()
        finally:
            document.close()

    return ParsedDoc(blocks=build_blocks(runs), page_count=page_count)
