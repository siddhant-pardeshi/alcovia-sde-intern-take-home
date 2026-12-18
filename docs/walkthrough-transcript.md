# Walkthrough transcript

A 110-second narrated tour of this build. The narration is a synthesized voice
(Microsoft Heera, via Windows' speech API); the animation is rendered frame by
frame from this repository's own service and claims nothing the code does not
do. Scene times are approximate.

## 0:00 — Hello

Hi! Let me walk you through this build: the problem it solves, and exactly how
it's solved.

## 0:06 — The problem

Alcovia is adding an A.I. assistant for teens, parents and coaches. But a model
can be talked into asking for anything. So privacy can't depend on the prompt.
It has to live in the tools.

## 0:18 — The contract

This is the tool layer: eight tools the assistant may call. Every call sends
exactly three fields: the caller, their role, and the arguments. And every
answer comes back in one envelope: okay, with data. Or not okay, with one of
four error codes.

## 0:33 — Every call, three gates

Each call passes three gates, enforced in code. Identity: the caller must match
their registered role. Scope: you only ever reach the students linked to you.
Rules: notice periods, monthly limits, breaks and clashes, checked before
anything changes.

## 0:49 — A refusal never leaks

And here's the sweet part. Scope is decided before the records are even looked
up. So another family's student, and a student that doesn't exist, get the exact
same forbidden reply, byte for byte. A refusal never leaks which I.D.s are real.

## 1:04 — Allow-lists

Responses are allow-lists. Phone numbers, emails, mentor I.D.s, internal
notes: none of it ever leaves the service.

## 1:13 — Actions are real

Actions are real. Each one is appended to a log, and flushed to disk before the
caller is told. On restart, the log replays through the same rules. So moves,
allowances and task I.D.s survive.

## 1:26 — Time is pinned

Time is fixed too. The dataset pins the current moment, sessions are compared
as real instants, and a session counts as past from the moment it starts.

## 1:35 — Try it

There's a big test suite that talks to a real server, a one-command local run,
and a live demo you can click. Just remember: on the hosted demo, storage is
per instance. So run the real checks locally. Thanks for watching!
