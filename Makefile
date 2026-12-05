# Bloo AI — Windows-first. Every target pins the compose project to `blooai`.
#
#   make db        start Postgres only (dev)
#   make dev       start Postgres + API + worker on the host
#   make full      build + run everything in Docker
#   make upgrade   git pull -> rebuild -> migrate -> sync content
#   make sync      re-scan content/ and data/uploads, ingest what changed
#   make check     ruff + pyright + pytest

COMPOSE := docker compose -p blooai -f docker-compose.yml
PS := powershell -NoProfile -ExecutionPolicy Bypass -File

.PHONY: db dev full down logs upgrade sync check fmt typecheck test seed

db:
	$(COMPOSE) up -d db

dev:
	$(PS) scripts/dev.ps1

full:
	$(COMPOSE) --profile full up -d --build

down:
	$(COMPOSE) --profile full down

logs:
	$(COMPOSE) logs -f --tail=100

upgrade:
	$(PS) scripts/upgrade.ps1

sync:
	$(PS) scripts/sync.ps1

seed:
	$(PS) scripts/seed.ps1

check: fmt typecheck test

fmt:
	uv run ruff check py

typecheck:
	uv run pyright

test:
	uv run pytest -q
