from bloo.ingest.chunk import ChunkOptions, chunk_blocks, estimate_tokens
from bloo.parse import Block


def test_estimate_tokens_rounds_up():
    assert estimate_tokens("") == 0
    assert estimate_tokens("a") == 1
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2


def test_heading_is_breadcrumb_not_its_own_chunk():
    blocks = [
        Block.heading(1, "Fees"),
        Block.heading(2, "Hostel"),
        Block.para("The hostel fee is 48000 per semester."),
    ]
    chunks = chunk_blocks(blocks)
    assert len(chunks) == 1
    assert chunks[0].section_path == "Fees > Hostel"
    assert chunks[0].text.startswith("Fees > Hostel\n\nThe hostel fee")
    assert chunks[0].chunk_type == "prose"


def test_sibling_heading_replaces_deeper_level():
    blocks = [
        Block.heading(1, "Fees"),
        Block.heading(2, "Hostel"),
        Block.para("Hostel text."),
        Block.heading(2, "Tuition"),
        Block.para("Tuition text."),
    ]
    chunks = chunk_blocks(blocks)
    assert [c.section_path for c in chunks] == ["Fees > Hostel", "Fees > Tuition"]


def test_table_rows_are_never_cut():
    rows = ["Item | Fee"] + [f"Row-{i} | {i}" for i in range(8)]
    chunks = chunk_blocks([Block.table("\n".join(rows))])
    assert len(chunks) == 1
    for row in rows:
        assert row in chunks[0].text
    assert chunks[0].chunk_type == "table"


def test_long_table_repeats_header_and_keeps_rows_whole():
    header = "Item | Fee | Deadline"
    rows = [f"Hostel-{i} | {48000 + i} | 15 Aug" for i in range(120)]
    chunks = chunk_blocks([Block.heading(1, "Fees"), Block.table("\n".join([header, *rows]))])

    assert len(chunks) > 1
    seen: list[str] = []
    for chunk in chunks:
        lines = chunk.text.split("\n\n", 1)[1].splitlines()
        assert lines[0] == header
        assert len(lines) > 1
        for line in lines[1:]:
            assert line in rows
            seen.append(line)
    assert seen == rows


def test_chunk_cap_is_respected():
    sentence = "Students must carry their identity card at all times on campus."
    blocks = [Block.heading(1, "Rules"), Block.para(" ".join([sentence] * 120))]
    for chunk in chunk_blocks(blocks):
        assert chunk.token_count <= 600


def test_overlap_repeats_a_tail_sentence():
    a = "The library opens at eight and closes at ten on weekdays."
    b = "The reading room stays open around the clock during exams."
    opts = ChunkOptions(target_tokens=24, overlap_tokens=12)
    chunks = chunk_blocks([Block.para(f"{a} {b} {a} {b} {a}")], opts)
    assert len(chunks) > 1
    assert a in chunks[0].text and a in chunks[1].text
