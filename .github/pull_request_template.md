# Pull request

## Work package

- WP: `WP-__`
- Branch: `wp-__-<slug>`
- Owner: @

## What changed

<!-- one paragraph, no bullet soup -->

## Acceptance checks

Copy the WP's acceptance list from `PLAYBOOK.md` §10 and tick what you verified.

- [ ] 
- [ ] 

Evidence (command output, test name, or screenshot path):

```
```

## Gate

- [ ] `uv sync` — clean
- [ ] `uv run ruff check py` — All checks passed
- [ ] `uv run pyright` — 0 errors
- [ ] `uv run pytest -q` — 0 failed
- [ ] `scripts\start.ps1` still serves `/`, `/admin`, `/health`

## Constraints (reject the PR if any is false)

- [ ] Python runtime — no Node, npm, or JS framework added; Rust crates stay oracle-only
- [ ] One Postgres — no Redis, Qdrant, MinIO, or second datastore
- [ ] Ports unchanged: 27432 / 27810
- [ ] No `.pdf` link or `file_path` exposed in `/api/chat` responses
- [ ] No new dependency without a one-line justification above
- [ ] No secrets, no `.env`, no `data/` committed
- [ ] `D:\Trivya-Data-Pipeline` untouched

## Screenshots

<!-- UI changes require before/after -->
