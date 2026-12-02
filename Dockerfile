# Bloo AI - API + worker in one image (UI + JSON API + ingest loop).# Devs run `uv run python -m bloo.api` on the host; this image is for the
# demo/review build. The Rust crates are not part of the runtime image.

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

RUN pip install --no-cache-dir "uv==0.11.*"

WORKDIR /app

# Dependency layer: only re-runs when the lockfile or package metadata changes.
COPY pyproject.toml uv.lock ./
COPY py ./py
RUN uv sync --frozen --no-dev

COPY templates ./templates
COPY static ./static
COPY migrations ./migrations
COPY content ./content

ENV BLOO_BIND=0.0.0.0:27810 \
    BLOO_DATA_DIR=/data \
    BLOO_CONTENT_DIR=/content \
    BLOO_AUTO_MIGRATE=1

EXPOSE 27810

HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:27810/health')" || exit 1

# The worker is a second process; the API stays PID 1 so signals stop the container.
CMD ["sh", "-c", "python -m bloo.worker & exec python -m bloo.api"]
