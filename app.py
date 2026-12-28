"""Vercel FastAPI entry point. Keep the source tree and template paths together."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "py"))

from bloo.api.public import app as app  # noqa: E402
