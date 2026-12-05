"""Bloo AI - Python runtime.

FastAPI + Jinja2 + asyncpg. Python is the only runtime in this repository; the
module boundaries (core, parse, ingest, rag, api) keep each layer independently
testable. The Rust implementation was removed in December 2026.
"""

__version__ = "0.1.0"
