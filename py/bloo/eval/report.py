"""Snapshot I/O, the before/after table and the baseline regression check."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

METRIC_ORDER = (
    "hit@5",
    "recall@10",
    "mrr",
    "refusal_accuracy",
    "faithfulness",
    "answer_relevance",
    "citation_precision",
)


def utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def utc_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def snapshot_path(directory: Path, suite: str, stamp: str | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{suite}-{stamp or utc_stamp()}.json"


def write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def read_json(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def previous_snapshot(
    directory: Path, suite: str, exclude: Path | None = None
) -> dict[str, object] | None:
    candidates = sorted(directory.glob(f"{suite}-*.json"))
    if exclude is not None:
        candidates = [path for path in candidates if path.resolve() != exclude.resolve()]
    if not candidates:
        return None
    return read_json(candidates[-1])


def _metric(metrics: dict[str, object], name: str) -> float | None:
    value = metrics.get(name)
    if value is None:
        return None
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def print_table(
    current: dict[str, float | None],
    previous: dict[str, object] | None,
) -> None:
    before = previous.get("metrics", {}) if previous else {}
    assert isinstance(before, dict)
    print(f"{'metric':<22}{'previous':>10}{'current':>10}{'delta':>10}")
    for name in METRIC_ORDER:
        if name not in current:
            continue
        now = current[name]
        old = _metric(before, name)
        now_text = "n/a" if now is None else f"{now:.3f}"
        old_text = "n/a" if old is None else f"{old:.3f}"
        delta_text = "n/a"
        if now is not None and old is not None:
            delta_text = f"{now - old:+.3f}"
        print(f"{name:<22}{old_text:>10}{now_text:>10}{delta_text:>10}")


def baseline_regression(
    current: dict[str, float | None],
    baseline: dict[str, object],
    metric: str = "hit@5",
    max_drop: float = 0.05,
) -> tuple[bool, str]:
    """Return (ok, message). A missing baseline or metric is not a regression."""
    metrics = baseline.get("metrics", {})
    if not isinstance(metrics, dict):
        return True, "baseline has no metrics"
    old = _metric(metrics, metric)
    now = current.get(metric)
    if old is None or now is None:
        return True, f"baseline has no {metric}"
    if now < old - max_drop:
        return False, f"{metric} {old:.3f} -> {now:.3f} (drop > {max_drop:.2f})"
    return True, f"{metric} {old:.3f} -> {now:.3f}"
