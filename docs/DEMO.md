# 90-second demo

The shortest path that shows the whole product: grounded answer, verbatim
citation, honest refusal, publish gate, and the offline fallback. Rehearse once
with the network up; keep the offline toggle as insurance for the live run.

## Preflight (2 minutes before)

```powershell
scripts\start.ps1            # Postgres + API + worker
scripts\start-thx01.ps1      # optional: THX-01 routing/faithfulness sidecar
Invoke-RestMethod http://127.0.0.1:27810/health
```

Expected health: `status: ok`, `llm_configured: true`, `decider: thx-01`.
Open <http://127.0.0.1:27810> and <http://127.0.0.1:27810/admin> once so the
pages are warm.

## The script

| Time | Do | Say | Expected |
|---|---|---|---|
| 0:00 | Open <http://127.0.0.1:27810> | "Students ask in plain English; answers come only from published campus documents." | Chat page with five suggestion chips |
| 0:05 | Click **What is the hostel fee per semester?** | "Watch the answer stream in, then the citation." | "Rs 48,000 per semester, payable before 15 August 2026", then a quote card from `fees.md` |
| 0:20 | Type **What is the deadline for the merit scholarship?** | "Same pipeline, different document." | "30 September 2026 at the administrative office" + quote |
| 0:35 | Type **Who won the 2011 cricket world cup?** | "It refuses instead of guessing." | "I couldn't find that in the campus documents…" with no citation cards |
| 0:50 | Open `/admin` | "Nothing is answerable until it is published." | Stats row: 18 documents, 18 published, 106 chunks; document table |
| 1:05 | Click a document, show **Publish / Unpublish / Re-ingest** | "One switch controls the retrieval gate." | Status badge and job list |
| 1:15 | Toggle **Offline demo mode** on | "If the venue Wi-Fi or the model provider dies, the demo still works." | Badge changes to `on` |
| 1:20 | Back on the chat page, ask the hostel fee again with the network off (or `LLM_BASE_URL` pointed at a dead port) | "Same question, cached answer, clearly labelled." | Amber "Offline demo answer" badge + the same citation |
| 1:30 | Toggle offline off | "Live model again." | Badge disappears on the next answer |

## If the model is slow

The free NVIDIA NIM tier occasionally takes 15-25 seconds for the first token.
Do not fill the silence with a new question. Either keep talking about the
citation contract, or flip offline mode on and use the cached hostel-fee answer;
the badge makes the substitution explicit.

## If something is down

```powershell
Invoke-RestMethod http://127.0.0.1:27810/health   # API + DB
Invoke-RestMethod http://127.0.0.1:8095/health    # THX-01 (optional)
docker ps --filter name=blooai-db                 # Postgres
Get-Content data\api.err.log -Tail 30             # API errors
Get-Content data\worker.err.log -Tail 30          # ingest errors
```

If `/health` says `llm_configured: false`, `.env` is missing `LLM_API_KEY`.
If answers refuse everything, check that the documents are `published` and the
worker is running (`scripts\start.ps1` starts both).

## Fresh-clone acceptance

Measured on 2026-12-06 with the database volume removed first:

```text
clone            1.7 s
upgrade.ps1     84.3 s   (warm Docker layer cache; includes 18-doc seed)
first answer     1.4 s   (live NIM, 1 citation)
total           85.7 s
```

The first answer was "The hostel fee is Rs 48,000 per semester, payable before
15 August 2026 [1]." with one citation and `route=lookup`. A cold image build
adds a few minutes for the base image and Python wheels; the 10-minute budget
still holds.

## Reset between rehearsals

```powershell
scripts\smoke-wp03.ps1 -UseRunning   # truncates, re-ingests, re-publishes the seed corpus
```

That leaves 18 published documents and 106 chunks, which is the state this
script assumes.
## Screens

| | |
|---|---|
| ![Chat landing](screenshots/01-chat.png) | ![Streaming answer](screenshots/02-streaming.png) |
| **01** Chat landing with suggestion chips | **02** Answer streaming in token by token |
| ![Citations](screenshots/03-citations.png) | ![Refusal](screenshots/04-refusal.png) |
| **03** Grounded answer with verbatim citations | **04** Out-of-scope question refused, no citations |
| ![Admin](screenshots/05-admin.png) | ![Document detail](screenshots/06-document.png) |
| **05** Knowledge console, stats and offline toggle | **06** Document detail with publish controls |
| ![Chunks](screenshots/07-chunks.png) | ![Offline](screenshots/08-offline.png) |
| **07** Chunk inspector with section and page | **08** Cached answer with the amber offline badge |
