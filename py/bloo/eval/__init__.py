"""Evaluation harness: retrieval and generation metrics over a golden set."""

from bloo.eval.golden import GoldenQuestion, load_golden

__all__ = ["GoldenQuestion", "load_golden"]
