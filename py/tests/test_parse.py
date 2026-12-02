from bloo.parse import Format, parse
from bloo.parse.html import parse_html
from bloo.parse.md import parse_markdown
from bloo.parse.text import parse_text


def test_markdown_strips_bom_and_emphasis_markers():
    doc = parse_markdown(
        b"\xef\xbb\xbf# Fees\n\nThe **hostel** fee is _48000_.\n"
    )
    assert [b.kind for b in doc.blocks] == ["heading", "para"]
    assert doc.blocks[0].text == "Fees"
    assert doc.blocks[0].level == 1
    assert doc.blocks[1].text == "The hostel fee is 48000."


def test_markdown_tables_become_pipe_rows():
    doc = parse_markdown(
        b"| Item | Fee |\n| --- | --- |\n| Hostel | 48000 |\n| Mess | 3200 |\n"
    )
    table = doc.blocks[0]
    assert table.kind == "table"
    assert table.text == "Item | Fee\nHostel | 48000\nMess | 3200"


def test_markdown_list_items_are_blocks():
    doc = parse_markdown(b"- first\n- second\n")
    assert [b.kind for b in doc.blocks] == ["list", "list"]
    assert [b.text for b in doc.blocks] == ["first", "second"]


def test_text_normalises_bom_and_newlines():
    doc = parse_text(b"\xef\xbb\xbfA\r\nline\r\n\r\nB")
    assert [b.text for b in doc.blocks] == ["A line", "B"]


def test_html_drops_boilerplate_and_reads_tables():
    html = b"""<html><head><title>Campus</title></head><body>
      <nav>ignore</nav>
      <main>
        <h1>Fees</h1>
        <p>The hostel fee is <b>48000</b>.</p>
        <script>bad()</script>
        <table><tr><th>Item</th><th>Fee</th></tr>
               <tr><td>Hostel</td><td>48000</td></tr></table>
      </main>
      <footer>ignore</footer>
    </body></html>"""
    doc = parse_html(html)
    assert doc.title == "Campus"
    assert [b.kind for b in doc.blocks] == ["heading", "para", "table"]
    assert doc.blocks[0].text == "Fees"
    assert doc.blocks[1].text == "The hostel fee is 48000."
    assert all("ignore" not in b.text and "bad" not in b.text for b in doc.blocks)


def test_format_detection():
    assert Format.from_hint(".MD") == Format.MARKDOWN
    assert Format.from_mime("text/html; charset=utf-8") == Format.HTML
    assert Format.from_hint("bin") is None
    doc = parse(b"# Title\n\nBody", Format.MARKDOWN)
    assert doc.blocks[0].text == "Title"
