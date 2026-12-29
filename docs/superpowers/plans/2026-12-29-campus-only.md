# Campus-only replies Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give students a relevant response without a routine admin referral.

**Architecture:** Separate social and unrelated intents before generation. Use shared refusal copy and recognition for weak matches and unsupported generated answers.

**Tech Stack:** Python, THX-01, existing chat API and pytest.

**Spec:** docs/superpowers/specs/2026-12-29-campus-only-replies-design.md

## Global Constraints

Only published evidence supports campus facts. Keep the model, UI and hosting unchanged.

## Review Focus

- Mixed requests retain the campus question.
- Weak retrieval alone never implies off-topic intent.
- Social turns receive no sources.
- Ambiguous registration requests get a clarification.
- Offline cache misses never produce fabricated campus facts.

### Task 1: Campus-only routing and delivery

**Files:** py/bloo/rag/{prompt,thx,retrieve}.py, py/bloo/api/routes/chat.py;
py/tests/{test_chat_activity,test_rag}.py.

**Interfaces:** Keep conversation_reply(question: str) -> str | None and
is_refusal(text: str) -> bool. Add unsupported_reply(question: str) -> str.

- [ ] Add parametrized JSON and SSE tests for greetings, registration, unrelated questions, missing festival dates and cache misses. Check `assert not citations` and refusal flags. Test `assert conversation_reply("Hi, when does the library open?") is None`.
- [ ] Run `uv run pytest -q py/tests/test_chat_activity.py py/tests/test_rag.py` and confirm new failures.
- [ ] Narrow THX criteria, preserve campus requests, distinguish unsupported facts from redirects, and update generation instructions and refusal detection. Share decisions across response formats and keep errors distinct from missing evidence.
- [ ] Repeat focused tests, run repository checks, and verify live examples plus a cited library query. Expect consistent replies without unrelated citations.
- [ ] Commit only the listed changes and plan on wp-13-campus-only and open a PR.
