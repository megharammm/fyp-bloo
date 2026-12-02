"""Run the API: `uv run python -m bloo.api`."""

from __future__ import annotations

import logging

import uvicorn

from bloo.core.config import load_config


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    cfg = load_config()
    host, _, port = cfg.bind.rpartition(":")
    uvicorn.run(
        "bloo.api.app:app",
        host=host or "127.0.0.1",
        port=int(port or "27810"),
        log_level="info",
        workers=1,
    )


if __name__ == "__main__":
    main()
