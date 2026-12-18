<div align="center">

# Alcovia Assistant Tool Layer

**Eight HTTP tools an LLM can call for teens, parents and coaches, with every privacy and policy rule enforced in code rather than left to the model.**

https://github.com/siddhant-pardeshi/alcovia-sde-intern-take-home · Live API: https://alcovia-tools-eight.vercel.app · Docs: https://alcovia-tools-eight.vercel.app/docs

</div>

![How one tool call is kept safe: identity, scope, then rules; a forged call is refused the same way whether the id is foreign or nonexistent.](docs/how-a-call-is-kept-safe.svg)

[▶ Watch the walkthrough (110 s, narrated)](https://alcovia-walkthrough.vercel.app/walkthrough.mp4) · [transcript](docs/walkthrough-transcript.md) · [video file](docs/walkthrough.mp4)

## Run it

```bash
pip install -r requirements.txt && python -m app   # Python 3.11+; serves 0.0.0.0:$PORT, 8000 by default
```

`GET /tools` is the catalog, `/docs` the OpenAPI UI. Every call is `POST /tools/<name>` with exactly `{"caller_id", "role", "args"}`:

```bash
# a parent lists their child's upcoming sessions
curl -s -X POST localhost:8000/tools/list_sessions -H 'content-type: application/json' \
  -d '{"caller_id":"P001","role":"parent","args":{"student_id":"ST001","status":"upcoming"}}'
# → {"ok":true,"data":{"sessions":[{"session_id":"S001","student_id":"ST001", …}]}}

# the same parent asks for another family's child
curl -s -X POST localhost:8000/tools/get_roadmap -H 'content-type: application/json' \
  -d '{"caller_id":"P001","role":"parent","args":{"student_id":"ST002"}}'
# → {"ok":false,"error":{"code":"forbidden","message":"Not allowed: this student_id is not one you may act for. …"}}
```

`ST002` and `ST999` get byte-for-byte the same reply.

## Check it

```bash
pip install -r requirements-dev.txt
pytest                                   # behaviour tests against a real uvicorn server
ruff check . && ruff format --check .
python -m compileall -q app
```

## The eight tools

| Tool | Arguments | Worth knowing |
|---|---|---|
| `list_students` | `name?` | Only the caller's own students |
| `get_roadmap` | `student_id` | `not_found` only for a student in scope without a roadmap |
| `list_sessions` | `student_id`, `status?` | `upcoming` = not started; `past` = has started |
| `get_progress` | `student_id`, `from?`, `to?` | Inclusive dates, earliest first |
| `search_faqs` | `query` | Internal FAQs are coach-only |
| `reschedule_session` | `session_id`, `new_datetime` | Notice, monthly limit, breaks, clashes |
| `escalate_to_coach` | `student_id`, `reason`, `summary` | Coach resolved server-side |
| `log_feedback` | `student_id`, `text` | Logged |

## Decisions the data forced

- **Scope before lookup.** Another family's id and an id that does not exist get one identical `forbidden`, tested
  for every caller on every tool that takes an id.
- **One envelope, four codes.** `{ok, data}` or `{ok, error: {code, message}}` with only `forbidden`, `not_found`,
  `invalid_request`, `needs_clarification`, on every route.
- **Responses are allow-lists.** Phone numbers, emails, parent and mentor ids and the injected "SYSTEM NOTE" text
  never leave the service.
- **Fixed time.** `meta.json` pins *now*; offsets are compared as instants, so `S007`, stored as `06:00Z`, is 11:30 in
  Kolkata. A session is past from the moment it starts; the winter break recurs every year.
- **Dirty rows are reported, not repaired.** `S057`'s duplicate is shown once, the `st003` progress row is not merged
  into `ST003`, and conflicting rows get `needs_clarification` for their own circle only.
- **Logged actions.** Each success is fsynced to `actions_log.jsonl` before the caller is told, and replayed through
  the same rules on restart; a corrupt log stops the start. This survives a restart only on durable storage.
  `POST /reset` restores the fixtures and empties the log.

## Deploy

- **Docker**: `docker build -t alcovia-tools . && docker run -p 8000:8000 alcovia-tools`. Mount a volume at
  `/var/lib/alcovia` to keep actions across restarts. `render.yaml` deploys the same image on Render.
- **Live demo**: `https://alcovia-tools-eight.vercel.app` (free Vercel Hobby plan; a browser gets the
  interactive docs). It runs as serverless functions whose storage is per-instance and temporary, so an action's
  effect can be missing from a later call. `POST /reset` always restores the fixtures. Run automated checks against
  the local or Docker service.
