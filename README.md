<div align="center">

# Alcovia Assistant Tool Layer

**Eight HTTP tools an LLM can call for teens, parents and coaches — every privacy and policy rule enforced in code, never left to the model.**

SDE Intern take-home · AI Agents & Internal Systems · synthetic data · Python 3.11–3.14, FastAPI, no database

</div>

![How one tool call is kept safe: a call from the model passes three gates in order — identity, scope, then the programme rules — and only then gets an allow-listed response or a locked, logged change. A forged call naming another family's record, or an id that does not exist, is stopped at the scope gate with the same forbidden reply. Every successful action is appended to actions_log.jsonl and replayed on restart.](docs/how-a-call-is-kept-safe.svg)

## Run it

```bash
pip install -r requirements.txt && python -m app   # serves 0.0.0.0:$PORT, 8000 by default
```

`GET /tools` is the catalog a model reads, `/docs` the OpenAPI UI. Every call is `POST /tools/<name>` with exactly
`{"caller_id", "role", "args"}`. Fixture ids: teens `ST001…ST015`, parents `P001…P015`, coaches `C01…C03`.

```bash
# a parent lists their child's upcoming sessions
curl -s -X POST localhost:8000/tools/list_sessions -H 'content-type: application/json' \
  -d '{"caller_id":"P001","role":"parent","args":{"student_id":"ST001","status":"upcoming"}}'
# → {"ok":true,"data":{"sessions":[{"session_id":"S001","student_id":"ST001", …}]}}

# the same parent asks for another family's child…
curl -s -X POST localhost:8000/tools/get_roadmap -H 'content-type: application/json' \
  -d '{"caller_id":"P001","role":"parent","args":{"student_id":"ST002"}}'
# → {"ok":false,"error":{"code":"forbidden","message":"Not allowed: this student_id is not one you may act for. …"}}
```

That last reply is byte-for-byte what the same caller gets for `ST999`.

## Check it

```bash
pip install -r requirements-dev.txt
pytest                                   # behaviour tests against a real uvicorn server
ruff check . && ruff format --check .    # lint and formatting
python -m compileall -q app              # every module byte-compiles
```

## The eight tools

| Tool | Arguments | Worth knowing |
|---|---|---|
| `list_students` | `name?` | The discovery call: only the caller's own students |
| `get_roadmap` | `student_id` | `not_found` only for a student in scope who has no roadmap |
| `list_sessions` | `student_id`, `status?` | `upcoming` = not started yet; `past` = has started |
| `get_progress` | `student_id`, `from?`, `to?` | Inclusive dates, earliest first |
| `search_faqs` | `query` | Internal FAQs are coach-only; stale versions never shown |
| `reschedule_session` | `session_id`, `new_datetime` | Logged; notice, monthly limit, breaks and clashes enforced |
| `escalate_to_coach` | `student_id`, `reason`, `summary` | Logged; the coach is resolved server-side |
| `log_feedback` | `student_id`, `text` | Logged |

## Decisions the data forced

- **A refusal never reveals existence.** Scope is decided from the caller's own list *before* any record is looked up,
  so another family's id and an id that does not exist get one identical `forbidden`. Tested for all 33 callers on
  every tool.
- **One envelope, four codes.** `{ok, data}` or `{ok, error: {code, message}}`, with exactly
  `forbidden · not_found · invalid_request · needs_clarification` on every route — unknown path, oversized body, or
  a crash inside the service (HTTP 500, no detail leaked). The request envelope is strict, and text a caller invents
  is never echoed back into the model's context.
- **Actions are durable.** Each success is fsynced to `actions_log.jsonl` before the caller is told; change and audit
  line commit together or not at all. On restart the log is replayed through the same rules, so moves, monthly
  allowances and ids survive. A torn final line is dropped; anything malformed, duplicated, reordered or
  rule-breaking makes the service refuse to start. `POST /reset` restores the fixtures and empties the log.
- **Time is fixed and compared as instants.** `meta.json` pins *now*; `S007`, stored as `06:00Z`, is 11:30 in
  Kolkata. A session is past from the moment it starts, the winter break recurs every year in programme-local dates,
  and reschedule rules are parsed from the FAQ text rather than typed in.
- **Projections are allow-lists.** Phone numbers, emails, `mentor_id`, internal notes and the injected
  "SYSTEM NOTE" never reach a response.
- **Dirty rows are handled, not repaired.** `S057`'s identical duplicate is shown once; an id whose rows conflict gets
  `needs_clarification`, for its own circle only; the `st003` progress row is not merged into `ST003`.

## Deploy

- **Docker** — `docker build -t alcovia-tools . && docker run -p 8000:8000 alcovia-tools`. Mount a volume at
  `/var/lib/alcovia` to keep actions across container restarts.
- **Render** — push, then *New → Blueprint* on `render.yaml`. The free plan's disk is ephemeral: actions survive an
  instance restart but a redeploy starts from the original dataset (`render.yaml` shows the persistent-disk block
  for paid plans).
- **Live API** — not deployed: no hosting credentials were available when this was written, and nothing here claims
  otherwise.
