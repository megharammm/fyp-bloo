"""Cached answers for the offline demo (WP-08).

The demo corpus has ten questions with hand-checked answers and verbatim quotes.
When the chat model is unreachable and the `offline_demo` setting is on, the API
serves one of these instead of an error. The UI labels every such answer, so a
cached reply is never mistaken for a live model reply.

Quotes must stay verbatim substrings of the seed documents; a unit test enforces
that against `content/seed/`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import asyncpg

OFFLINE_MODEL = "offline-cache"


@dataclass(frozen=True, slots=True)
class CachedAnswer:
    question: str
    answer: str
    citations: tuple[dict[str, object], ...]
    aliases: tuple[str, ...] = ()


def _cite(title: str, section: str, quote: str) -> dict[str, object]:
    return {
        "title": title,
        "section_path": section,
        "kind": "md",
        "url": None,
        "page_label": None,
        "quote": quote,
        "score": 1.0,
    }


CACHED: tuple[CachedAnswer, ...] = (
    CachedAnswer(
        question="What is the hostel fee per semester?",
        aliases=("How much is the hostel fee per semester?",),
        answer=(
            "The hostel fee is Rs 48,000 per semester, payable before 15 August 2026. "
            "Mess charges are billed separately at Rs 3,200 per month [1]."
        ),
        citations=(
            _cite(
                "fees.md",
                "Fees and Payments > Hostel Fee",
                "The hostel fee is Rs 48,000 per semester, payable before 15 August 2026.",
            ),
        ),
    ),
    CachedAnswer(
        question="How many books can an undergraduate borrow?",
        answer=(
            "Undergraduate students may borrow four books at a time for fourteen days, "
            "with a seven-day renewal if nobody else has reserved the book [1]."
        ),
        citations=(
            _cite(
                "library.md",
                "Library Services > Borrowing",
                "Undergraduate students may borrow four books at a time for fourteen days.",
            ),
        ),
    ),
    CachedAnswer(
        question="When does the revaluation window open?",
        answer=(
            "Revaluation applications open three days after the result announcement and "
            "close after ten days; the fee is Rs 500 per paper [1]."
        ),
        citations=(
            _cite(
                "exams.md",
                "Examinations and Results > Revaluation",
                "Applications for revaluation open three days after the result announcement "
                "and close after ten days.",
            ),
        ),
    ),
    CachedAnswer(
        question="Which bus route goes to the north campus?",
        answer=(
            "Route 4 serves the north campus and the railway station, departing every "
            "30 minutes [1]."
        ),
        citations=(
            _cite(
                "transport.md",
                "Transport and Bus Routes > City Bus Routes",
                "Route 4 serves the north campus and the railway station, departing every "
                "30 minutes.",
            ),
        ),
    ),
    CachedAnswer(
        question="What are the mess timings?",
        answer=(
            "Breakfast is 07:30-09:30, lunch 12:30-14:00, and dinner 19:30-21:00. "
            "A late plate can be requested until 21:30 [1]."
        ),
        citations=(
            _cite(
                "hostel.md",
                "Hostel Rules and Facilities > Mess Timings",
                "Breakfast is served from 07:30 to 09:30, lunch from 12:30 to 14:00, and "
                "dinner from 19:30 to 21:00.",
            ),
        ),
    ),
    CachedAnswer(
        question="What is the tuition fee for the B.Tech programme?",
        answer=(
            "The tuition fee for the B.Tech programme is Rs 1,20,000 per year, payable in "
            "two installments of Rs 60,000 before 15 July and 15 December [1]."
        ),
        citations=(
            _cite(
                "fees.md",
                "Fees and Payments > Tuition Fee 2026-27",
                "Rs 1,20,000 per year, payable in two installments of Rs 60,000 before "
                "15 July and 15 December.",
            ),
        ),
    ),
    CachedAnswer(
        question="How do I apply for a hostel refund?",
        answer=(
            "Refunds are pro-rata: send a written application to the hostel warden within "
            "30 days of vacating the room [1]."
        ),
        citations=(
            _cite(
                "fees.md",
                "Fees and Payments > Refund Policy",
                "Refunds are pro-rata and require a written application to the hostel "
                "warden within 30 days of vacating the room.",
            ),
        ),
    ),
    CachedAnswer(
        question="What is the deadline for the merit scholarship?",
        aliases=("When do merit scholarship applications close?",),
        answer=(
            "Merit scholarship applications close on 30 September 2026 at the "
            "administrative office [1]."
        ),
        citations=(
            _cite(
                "fees.md",
                "Fees and Payments > Scholarships",
                "Applications close on 30 September 2026 at the administrative office.",
            ),
        ),
    ),
    CachedAnswer(
        question="When do end semester examinations begin?",
        answer=(
            "End semester examinations begin on 20 November 2026 and run until "
            "5 December 2026 [1]."
        ),
        citations=(
            _cite(
                "exams.md",
                "Examinations and Results > End Semester Examinations",
                "End semester examinations for the autumn term begin on 20 November 2026 "
                "and run until 5 December 2026.",
            ),
        ),
    ),
    CachedAnswer(
        question="How often does the campus shuttle run?",
        aliases=("What is the campus shuttle frequency?",),
        answer=(
            "The campus shuttle runs every 20 minutes from 07:00 to 21:00 between the main "
            "gate, the academic block and the hostels [1]."
        ),
        citations=(
            _cite(
                "transport.md",
                "Transport and Bus Routes > Campus Shuttle",
                "The campus shuttle runs every 20 minutes from 07:00 to 21:00 between the "
                "main gate, the academic block and the hostels.",
            ),
        ),
    ),
)


def normalise(question: str) -> str:
    """Lower-case, collapse whitespace, drop trailing punctuation."""

    text = re.sub(r"\s+", " ", question.strip().lower())
    return text.rstrip("?.! ")


_INDEX: dict[str, CachedAnswer] = {}
for _entry in CACHED:
    for _key in (_entry.question, *_entry.aliases):
        _INDEX[normalise(_key)] = _entry


def lookup(question: str) -> CachedAnswer | None:
    return _INDEX.get(normalise(question))


async def enabled(pool: asyncpg.Pool) -> bool:
    """Read the `offline_demo` flag; a missing table or key means off."""

    try:
        value = await pool.fetchval(
            "select value from app_settings where key = 'offline_demo'"
        )
    except Exception:
        return False
    if isinstance(value, bool):
        return value
    return str(value).strip().strip('"').lower() in ("1", "true", "yes")
