"""THX-01 client: routing and verbatim citation spans.

Every call is best-effort. If the model is down or slow, retrieval still
answers; THX-01 is an accelerator, never a hard dependency.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from bloo.core.config import Config


@dataclass(slots=True)
class Route:
    route: str
    topic: str | None
    confidence: float


class ThxClient:
    def __init__(self, cfg: Config) -> None:
        self._base = cfg.halx_base_url.strip().rstrip("/")
        self._key = (cfg.halx_api_key or "").strip() or None
        self._client = httpx.AsyncClient(
            timeout=6.0,
            headers={"User-Agent": "BlooAI/0.1.0"},
        )

    async def _post(self, body: dict) -> dict:
        headers = {}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        response = await self._client.post(
            f"{self._base}/v1/systemone", json=body, headers=headers
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"THX-01 HTTP {response.status_code}: {response.text[:200]}"
            )
        return response.json()

    async def route(self, question: str) -> Route | None:
        body = {
            "model": "thx-01",
            "state": question,
            "questions": {
                "route": {
                    "type": "choice",
                    "question": "What kind of request is this?",
                    "criteria": {
                        "lookup": "asks for a specific value, date, fee, contact or deadline",
                        "procedure": "asks how to do something: steps, process, eligibility, forms",
                        "chitchat": "greeting, thanks, small talk, not a campus question",
                        "out_of_scope": "cannot be answered from campus documents",
                    },
                },
                "topic": {
                    "type": "choice",
                    "question": "Which campus area does this concern?",
                    "criteria": {
                        "admissions": "application, eligibility, entrance, document checklist",
                        "fees": "tuition, hostel fee, refund, payment, scholarship, fine",
                        "hostel": "rooms, wardens, mess, rules, vacating, room allotment",
                        "exams": "timetable, results, revaluation, backlog, hall ticket",
                        "academics": "courses, credits, attendance, syllabus, departments",
                        "library": "books, journals, access, timings, membership",
                        "transport": "bus routes, timings, passes, parking",
                        "general": "anything else campus related",
                    },
                },
            },
        }

        try:
            out = await self._post(body)
            answers = out["answers"]
            choice = answers["route"]["choice"]
            confidence = float(
                (answers["route"].get("probabilities") or {}).get(choice, 0.0)
            )
            topic = answers.get("topic", {}).get("choice")
            return Route(route=choice, topic=topic, confidence=confidence)
        except Exception:
            return None

    async def excerpt(self, text: str, question: str) -> str | None:
        body = {
            "model": "thx-01",
            "state": {"document": text},
            "questions": {
                "support": {
                    "type": "excerpt",
                    "question": f"Which sentence answers: {question}?",
                }
            },
        }

        try:
            out = await self._post(body)
            quote = (out["answers"]["support"]["text"] or "").strip()
            if len(quote) > 8 and quote in text:
                return quote
        except Exception:
            pass
        return None
