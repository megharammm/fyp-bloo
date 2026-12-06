from pathlib import Path

from bloo.rag.offline import CACHED, lookup, normalise

SEED = Path(__file__).resolve().parents[2] / "content" / "seed"


def test_ten_cached_answers():
    assert len(CACHED) == 10


def test_questions_are_unique_after_normalising():
    keys = [normalise(entry.question) for entry in CACHED]
    assert len(set(keys)) == len(keys)


def test_every_quote_is_verbatim_corpus_text():
    for entry in CACHED:
        assert entry.citations, entry.question
        for citation in entry.citations:
            title = str(citation["title"])
            document = (SEED / title).read_text(encoding="utf-8")
            flat = " ".join(document.replace("*", "").split())
            quote = " ".join(str(citation["quote"]).split())
            assert quote in flat, (title, quote)


def test_lookup_ignores_case_whitespace_and_punctuation():
    entry = lookup("  WHAT IS THE HOSTEL FEE PER SEMESTER? ")
    assert entry is CACHED[0]
    assert lookup("How much is the hostel fee per semester") is CACHED[0]
    assert lookup("What is the capital of France?") is None


def test_offline_citations_have_the_api_shape():
    for entry in CACHED:
        for citation in entry.citations:
            assert set(citation) == {
                "title",
                "section_path",
                "kind",
                "url",
                "page_label",
                "quote",
                "score",
            }
            assert citation["url"] is None
            assert citation["page_label"] is None
