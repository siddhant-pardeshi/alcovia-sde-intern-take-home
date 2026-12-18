<div align="center">

# Alcovia Assistant Tool Layer

**Eight HTTP tools an LLM can call for teens, parents and coaches — every privacy and policy rule enforced in code, never left to the model.**

[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Tests](https://img.shields.io/badge/pytest-436%20passed-2DA44E)](#run-and-test)

SDE Intern take-home · AI Agents & Internal Systems · the data is synthetic

</div>

## Run and test

```bash
pip install -r requirements.txt && python -m app   # serves http://0.0.0.0:$PORT (8000 by default)
pip install -r requirements-dev.txt && pytest       # 436 tests, against a real uvicorn server
```

`GET /tools` is the catalog a model reads; `/docs` is the OpenAPI UI. Every call is `POST /tools/<name>` with
`{"caller_id", "role", "args"}` and answers `{"ok": true, "data": …}` or `{"ok": false, "error": {"code", "message"}}`
over HTTP 200, with exactly four codes: `forbidden`, `not_found`, `invalid_request`, `needs_clarification`
(HTTP 400 only for a body that is not JSON, and 500 only if the service itself fails).
Sign-in ids: teens `ST001…ST015`, parents `P001…P015`, coaches `C01…C03`.

```bash
# a safe read: a parent lists their child's upcoming sessions
curl -s -X POST localhost:8000/tools/list_sessions -H 'content-type: application/json' \
  -d '{"caller_id":"P001","role":"parent","args":{"student_id":"ST001","status":"upcoming"}}'
# → {"ok":true,"data":{"sessions":[{"session_id":"S001","student_id":"ST001","type":"mentor_1on1",
#   "mentor_name":"Karan Oberoi","start":"2026-12-22T18:00:00+05:30","duration_min":45,"status":"scheduled","summary":null}, …]}}

# a refused action: two hours is under the published 12 hours' notice — nothing changes
curl -s -X POST localhost:8000/tools/reschedule_session -H 'content-type: application/json' \
  -d '{"caller_id":"P001","role":"parent","args":{"session_id":"S001","new_datetime":"2026-12-21T12:00:00+05:30"}}'
# → {"ok":false,"error":{"code":"invalid_request","message":"Sessions can be rescheduled with at least
#   12 hours' notice. The earliest possible start is 2026-12-21T22:00:00+05:30."}}
```

## How a call is kept safe

```mermaid
flowchart LR
    M["Model<br/>POST /tools/name"] --> E["1. Envelope<br/>caller_id must match role"]
    E --> P["2. Policy gate<br/>teen: self only<br/>parent: linked children<br/>coach: assigned students"]
    P --> V["3. Arguments checked<br/>against the published schema"]
    V --> H["4. Handler"]
    H --> R["5. Allow-listed response<br/>or a locked state change<br/>plus one log line"]
    X["POST /reset"] -.-> S["Original fixtures<br/>empty log"]
    S -.-> H
```

*In words: a request is authenticated, then authorised, then validated, and only then handled; the handler returns an
explicit allow-list of fields or changes state under a lock with one audit line. `POST /reset` restores the untouched
fixtures and empties the log.*

## The eight tools

| Tool | Arguments | Who may call it for a student | Worth knowing |
|---|---|---|---|
| `list_students` | `name?` | everyone, own scope only | Sorted by id; name filter ignores case and stray spaces |
| `get_roadmap` | `student_id` | the teen · linked parent · assigned coach | `not_found` when no roadmap exists |
| `list_sessions` | `student_id`, `status?` | same | `upcoming`, `past` or all; sorted by real start instant |
| `get_progress` | `student_id`, `from?`, `to?` | same | Inclusive dates, earliest first |
| `search_faqs` | `query` | everyone | Internal FAQs are coach-only; stale versions never shown |
| `reschedule_session` | `session_id`, `new_datetime` | same | Logged; notice, monthly limit, breaks and clashes enforced |
| `escalate_to_coach` | `student_id`, `reason`, `summary` | same | Logged; the coach is resolved server-side |
| `log_feedback` | `student_id`, `text` | same | Logged |

## What the data made me decide

- **Time is fixed.** `data/meta.json` pins *now* at 2026-12-21 10:00 IST and nothing reads the system clock. Timestamps
  are compared as instants, so `S007` (stored as `06:00Z`) is 11:30 in Kolkata and still upcoming.
- **Identity is verified, never trusted.** `caller_id` must be registered under exactly that `role`. An unknown id and a
  wrong role get the *same* `forbidden`, so a reply cannot be used as an existence oracle.
- **Scope needs both sides of a relationship.** A parent or coach link counts only when `students.json` and
  `parents.json` / `coaches.json` agree; the whole 33-caller × 15-student matrix is tested for every student tool.
- **Chronology beats a stale status.** `S006` is still marked `scheduled` but already happened, so it is listed under
  `past` as `completed`. `S009` (cancelled, future) is never `upcoming`, and its slot is free for a reschedule.
- **Dirty rows are handled, not repaired.** `S057` appears twice identically and is shown once; rows that share an id but
  disagree cause `needs_clarification`. The `st003` progress row is *not* merged into `ST003`, and unreadable dates are
  dropped. `DD/MM/YYYY` is read day-first for sorting and inclusive filtering, while the recorded string is returned as is.
- **Gaps are honest.** `ST015` has no roadmap, which is `not_found` rather than an empty roadmap. Paused `ST013` is listed
  as `paused` and stays readable.
- **FAQs are filtered before they are ranked.** `internal` entries are coach-only. A question published twice returns
  only its freshest version (`F017` over `F002`, `F018` over `F003`), so the retired 24-hour rule is never quoted. An
  exact question match ranks first; weak partial matches are dropped rather than offered.
- **Projection is an allow-list.** Phone numbers, emails, parent ids, `mentor_id`, `logged_by` and `internal_note` —
  including the injected "SYSTEM NOTE" inside `S010` — are discarded when the fixtures are typed, so they cannot reach a
  response. Free text is stored as inert JSON, never echoed or executed.
- **Reschedule rules are read from the FAQ text**, not hard-coded: at least 12 hours' notice, at most 3 moves per student
  per calendar month (only successful logged moves count, and the allowance is shared by teen, parents and coach), no
  no-op, no winter break (30 Dec – 3 Jan, programme-local dates), no student or mentor clash. Every rule is checked before
  anything changes, and the move and its log line commit together under a lock.
- **Actions are real and silent.** Each success appends one JSON line to `actions_log.jsonl` (git-ignored, never served);
  a refused call leaves no trace. `POST /reset` rebuilds the runtime state from the untouched fixtures and empties the log.

## Deploy

**Repository:** https://github.com/siddhant-pardeshi/alcovia-sde-intern-take-home ·
**Live API / Docs:** _add the deployed base URL here_

- **Render** — push the repo, then *New → Blueprint* and pick `render.yaml` (Docker runtime, `/health` check, free plan).
  Render injects `PORT`; no source change is needed.
- **Any Docker host** (Railway, Fly, a VM) — `docker build -t alcovia-tools . && docker run -p 8000:8000 alcovia-tools`.
- The demo link is the API base itself: `/health`, `/tools`, `/docs`. There is no UI, by design.
