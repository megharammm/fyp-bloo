"""Shared application state."""

from __future__ import annotations

from dataclasses import dataclass

import asyncpg
from jinja2 import Environment

from bloo.core.config import Config
from bloo.rag.embed import Embedder


@dataclass(slots=True)
class AppState:
    pool: asyncpg.Pool
    cfg: Config
    embedder: Embedder
    templates: Environment
    student_only: bool = False
