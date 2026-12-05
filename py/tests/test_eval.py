"""Unit tests for the eval harness: metrics, golden loading, reporting."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from bloo.core.config import Config
from bloo.eval.golden import load_golden
from bloo.eval.metrics import (
    citation_precision,
    cosine,
    hit_at_k,
    mean,
    recall_at_k,
    reciprocal_rank,
    refusal_accuracy,
)
from bloo.eval.report import (
    baseline_regression,
    previous_snapshot,
    print_table,
    read_json,
    snapshot_path,
    utc_stamp,
    write_json,
)
from bloo.rag.thx import ThxClient


def test_hit_at_k_uses_document_rank():
    assert hit_at_k(["a", "b", "c"], {"c"}, 5) == 1.0
    assert hit_at_k(["a", "b", "c"], {"c"}, 2) == 0.0
    assert hit_at_k([], {"c"}, 5) == 0.0


def test_recall_at_k_counts_only_relevant_documents():
    assert recall_at_k(["a", "b", "c"], {"b", "d"}, 3) == 0.5
    assert recall_at_k(["a", "b", "c"], {"b", "d"}, 1) == 0.0
    assert recall_at_k([], {"b"}, 10) == 0.0


def test_reciprocal_rank_uses_first_relevant_position():
    assert reciprocal_rank(["a", "b", "c"], {"b"}) == 0.5
    assert reciprocal_rank(["a", "b", "c"], {"c"}) == pytest.approx(1 / 3)
    assert reciprocal_rank(["a"], {"z"}) == 0.0


def test_refusal_accuracy_compares_decisions():
    assert refusal_accuracy([True, False, True], [True, True, True]) == pytest.approx(2 / 3)
    assert refusal_accuracy([], []) == 0.0


def test_refusal_accuracy_rejects_length_mismatch():
    with pytest.raises(ValueError, match="differ in length"):
        refusal_accuracy([True], [True, False])


def test_cosine_handles_orthogonal_and_zero_vectors():
    assert cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0
    with pytest.raises(ValueError, match="differ in length"):
        cosine([1.0], [1.0, 2.0])


def test_citation_precision_requires_verbatim_quotes():
    chunks = {
        ("Fees and Payments", "Fees > Hostel"): [
            "The hostel fee is Rs 48,000 per semester."
        ]
    }
    exact = [
        {
            "title": "Fees and Payments",
            "section_path": "Fees > Hostel",
            "quote": "The hostel fee is Rs 48,000 per semester.",
        }
    ]
    fabricated = [
        {
            "title": "Fees and Payments",
            "section_path": "Fees > Hostel",
            "quote": "The hostel fee is Rs 40,000 per semester.",
        }
    ]
    assert citation_precision(exact, chunks) == 1.0
    assert citation_precision(fabricated, chunks) == 0.0
    assert citation_precision([], chunks) == 0.0
    assert citation_precision(exact + fabricated, chunks) == 0.5


def test_mean_of_empty_is_zero():
    assert mean([]) == 0.0
    assert mean([1.0, 2.0]) == 1.5


def test_load_golden_accepts_singular_gold_doc_id(tmp_path: Path):
    path = tmp_path / "golden.yaml"
    path.write_text(
        '- id: q1\n  question: "Where?"\n  gold_doc_id: fees.md\n  category: fees\n',
        encoding="utf-8",
    )
    rows = load_golden(path)
    assert rows[0].gold_docs == ("fees.md",)
    assert rows[0].should_refuse is False


def test_load_golden_allows_refusal_rows_without_documents(tmp_path: Path):
    path = tmp_path / "golden.yaml"
    path.write_text(
        '- id: q1\n  question: "Unknown?"\n  should_refuse: true\n',
        encoding="utf-8",
    )
    rows = load_golden(path)
    assert rows[0].gold_docs == ()
    assert rows[0].should_refuse is True


def test_load_golden_requires_documents_for_answerable_rows(tmp_path: Path):
    path = tmp_path / "golden.yaml"
    path.write_text('- id: q1\n  question: "Where?"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="answerable rows need gold_docs"):
        load_golden(path)


def test_load_golden_rejects_duplicate_ids(tmp_path: Path):
    path = tmp_path / "golden.yaml"
    path.write_text(
        '- id: q1\n  question: "A?"\n  gold_docs: ["fees.md"]\n'
        '- id: q1\n  question: "B?"\n  gold_docs: ["fees.md"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate id"):
        load_golden(path)


def test_load_golden_rejects_an_empty_file(tmp_path: Path):
    path = tmp_path / "golden.yaml"
    path.write_text("[]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="non-empty YAML list"):
        load_golden(path)


def test_baseline_regression_fails_on_a_large_drop():
    ok, message = baseline_regression(
        {"hit@5": 0.84}, {"metrics": {"hit@5": 0.90}}
    )
    assert not ok
    assert "0.90" in message
    assert message.isascii()


def test_baseline_regression_tolerates_a_small_drop():
    ok, _ = baseline_regression({"hit@5": 0.85}, {"metrics": {"hit@5": 0.90}})
    assert ok


def test_baseline_regression_without_a_metric_passes():
    ok, message = baseline_regression({"hit@5": 0.10}, {"metrics": {}})
    assert ok
    assert "no hit@5" in message


def test_snapshot_path_is_stamped(tmp_path: Path):
    path = snapshot_path(tmp_path, "retrieval", "20260101T000000Z")
    assert path.name == "retrieval-20260101T000000Z.json"
    assert path.parent == tmp_path


def test_json_round_trip_and_previous_snapshot(tmp_path: Path):
    first = snapshot_path(tmp_path, "retrieval", "20260101T000000Z")
    second = snapshot_path(tmp_path, "retrieval", "20260102T000000Z")
    write_json(first, {"suite": "retrieval", "metrics": {"hit@5": 0.5}})
    write_json(second, {"suite": "retrieval", "metrics": {"hit@5": 0.6}})
    assert read_json(first)["suite"] == "retrieval"
    previous = previous_snapshot(tmp_path, "retrieval", exclude=second)
    assert previous is not None
    assert previous["metrics"] == {"hit@5": 0.5}


def test_print_table_shows_the_delta(capsys: pytest.CaptureFixture[str]):
    print_table({"hit@5": 0.90}, {"metrics": {"hit@5": 0.85}})
    out = capsys.readouterr().out
    assert "hit@5" in out
    assert "+0.050" in out


def test_print_table_handles_a_missing_metric(capsys: pytest.CaptureFixture[str]):
    print_table({"hit@5": 0.90, "faithfulness": None}, {"metrics": {}})
    out = capsys.readouterr().out
    assert "n/a" in out


def test_utc_stamp_is_sortable():
    stamp = utc_stamp()
    assert len(stamp) == 16
    assert stamp.endswith("Z")


def test_noul_reads_the_thx01_answer_shape(monkeypatch: pytest.MonkeyPatch):
    client = ThxClient(Config(halx_base_url="http://127.0.0.1:9"))

    async def fake_post(body: dict) -> dict:
        assert "CONTEXT:" in body["state"]["document"]
        return {"answers": {"supported": {"type": "noul", "noul": 0.82}}}

    monkeypatch.setattr(client, "_post", fake_post)
    assert asyncio.run(client.noul("context", "answer")) == pytest.approx(0.82)


def test_noul_returns_none_when_unavailable(monkeypatch: pytest.MonkeyPatch):
    client = ThxClient(Config(halx_base_url="http://127.0.0.1:9"))

    async def boom(body: dict) -> dict:
        raise RuntimeError("sidecar down")

    monkeypatch.setattr(client, "_post", boom)
    assert asyncio.run(client.noul("context", "answer")) is None


def test_noul_is_off_when_the_client_is_disabled():
    client = ThxClient(Config(halx_base_url="http://127.0.0.1:9"), enabled=False)
    assert asyncio.run(client.noul("context", "answer")) is None
