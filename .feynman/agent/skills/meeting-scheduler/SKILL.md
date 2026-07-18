---
name: meeting-scheduler
description: >-
  The auto-scheduling loop for the Deal-flow Matchmaker — the platform's net-new
  differentiator with no MES analog. Use whenever you are turning a positive reply into a
  booked meeting: finding mutual availability between a startup and NIC staff, proposing
  time slots, confirming a slot, or booking. Trigger it on phrases like "schedule a
  meeting", "find a time", "propose slots", "mutual availability", "calendar loop",
  "confirm/book the meeting", "meeting state machine", or anytime the LLM is about to hand
  out specific times. Governing rule: the LLM drafts the message, deterministic code owns
  the slots.
allowed-tools: Bash, read, write, edit
---

# Meeting Scheduler

The scheduling loop that fires after a positive outreach reply: look up when the startup
and a staff member are both free, propose a few slots, and book the one the startup picks.
Provenance: pattern doc §4.3 (meeting scheduling — greenfield, MES has no analog), §6.2
(idempotent, self-healing state transitions), §4.2 (the activity-event backbone this plugs
into). It extends the [outreach-funnel](../outreach-funnel/SKILL.md) skill's pipeline — the
funnel gets you to "replied"; this gets you to "booked".

## When to use this

- A partner (corporate/university/investor) or startup has replied positively and you need
  to convert that into a real meeting.
- You are computing overlap between two availability sets, slicing it into bookable slots,
  or reasoning about "what times can we offer?"
- You are moving a scheduled meeting between states (proposed → confirmed → booked, or
  rejected/expired) and need the transition to be safe under retries and duplicate events.
- Any moment the synthesis LLM is tempted to *state a specific time* in a draft. Stop and
  route through the deterministic engine — see the core principle below.

## Core principles (the why)

**The LLM drafts the message; deterministic code owns the slots.** An LLM asked to "suggest
a time" will happily invent 2:30pm Thursday whether or not anyone is free then, and it can't
do timezone arithmetic reliably. So the slots that ever reach a human come only from
`propose_slots()` over a computed intersection of two real calendars. The email body is
LLM-drafted prose *around* those fixed slots — never the times themselves. This is the same
discipline as the grounding rule for outreach (never invent an entity): here the "entity" is
a time, and a hallucinated meeting time burns trust with a real VC or corporate innovation
team just as badly as a fabricated portfolio fact (pattern doc §2, §9 #1).

**A meeting is its own state machine, not a field on the outreach row.** Booking has its own
lifecycle (proposed/confirmed/booked/rejected/expired) that outlives a single email. Modelling
it as a machine with explicit, testable transitions is what lets the loop survive the things
that *will* happen: a calendar webhook delivered twice, a startup double-clicking "confirm", a
retried job. Every one of those must be a no-op, not a second booking.

**Everything is UTC and timezone-aware.** Convert at the edge (the startup is in Sydney, staff
in Dublin), compute in UTC, render back at the edge. The engine *rejects* naive datetimes
rather than guessing — a scheduler that books the wrong hour is worse than one that refuses.

## The scheduling loop

```
outreach-funnel: match → draft → sent → REPLIED (positive)
        │
        ▼  (this skill)
  fetch availability(startup) + availability(staff)      ← two free/busy sets, UTC
        │
        ▼
  intersect(a, b)               ← pure: when are BOTH free?
        │
        ▼
  propose_slots(overlap, ...)   ← pure: bookable slots, lead-time + cap applied
        │
        ▼  LLM drafts the message around these fixed slots
  state: proposed  ──(TTL elapses)──▶ expired
        │
        │ startup picks a slot → confirm_slot()
        ▼
  state: confirmed ──(fallthrough)──▶ rejected / expired
        │
        │ calendar event created
        ▼
  state: booked  (terminal; replays are no-ops)
```

### Plugging into the activity-event backbone (§4.2)

Reuse the funnel's pattern, do not invent a parallel one. Every transition writes an
`activity_event` row (`meeting.proposed`, `meeting.confirmed`, `meeting.booked`,
`meeting.rejected`, `meeting.expired`) and a `SECURITY DEFINER` trigger routes the
notification via the data-driven `activity_event_routing` table. Two rules carry over
verbatim:

- **New event types are silent by default** — a new `meeting.*` type seeds a *disabled*
  routing row and stays quiet until an operator flips `enabled=true`. You don't spam a
  channel the day you deploy.
- **Notifications never break the transaction** — the trigger is wrapped so a Slack failure
  is logged, not raised. Booking a meeting must not fail because a notification did.

Emit the event *after* the state write commits, keyed by the same connection id the funnel
uses, so the deal-flow pipeline stays one auditable timeline from match to booked.

### Idempotent booking (one confirmed booking per connection)

A `(startup_id, partner_id)` connection holds **at most one** confirmed/booked slot. Enforce
it two ways, belt-and-braces:

1. **In the datastore** — a partial unique index (`WHERE state IN ('confirmed','booked')`) on
   the connection id. The write *is* the concurrency gate; a race loses on unique-violation
   rather than creating a second booking. This is the atomic-job-creation pattern from §6.2.
2. **In code** — `confirm_slot()` treats re-confirming the *same* slot as a no-op (returns
   `changed=False`) and rejects confirming a *different* slot while one is already held.
   Changing the time is an explicit reject-then-repropose, never a silent overwrite.

Mirror the webhook claim-first discipline (§6.1): on any replayed calendar event, check
current state first and do nothing if already booked — the safe action on a retry is "report
success without acting twice."

### Expiry of unconfirmed proposals

Proposals rot. A startup that never picks a slot must not leave the connection wedged in
`proposed` forever (pattern doc §9 #9 — the stuck-`processing` reports with no way out). Give
each proposal a TTL; a reaper cron flips `proposed` rows past their TTL to `expired`, which
frees the connection to re-propose (or hand back to a human). `expired` is terminal and its
`activity_event` lets ops see drop-off. Keep the reaper's transition legal by construction —
it only ever does `proposed → expired`, which `can_transition` permits.

### Never let the LLM own times

Concretely, in the draft-generation prompt: pass the already-chosen slots as fixed strings and
instruct the model to reference them verbatim, with the same prohibition style as the outreach
grounding prompts — *"use ONLY the meeting times provided below; never invent, shift, or offer
alternative times."* If the model needs to say "or suggest another time that suits you", that
routes back through `intersect`/`propose_slots`, not through the model's imagination.

## Deterministic helpers (scripts/)

Both are stdlib-only (Python 3.11+), importable and runnable as CLIs.

### `scripts/mutual_availability.py` — the pure availability engine

- `intersect(a_intervals, b_intervals) -> list[interval]` — overlap of two availability
  sets. Validates and merges messy input within each set first, rejects naive datetimes,
  normalises everything to UTC. Returns a sorted, non-overlapping list; empty when there's no
  common time.
- `propose_slots(intersection, duration_minutes, granularity_minutes=30, max_slots=3,
  min_lead_minutes=0, now=None) -> list[slot]` — slices the overlap into bookable slots of the
  required duration, stepping by `granularity_minutes`. A slot survives only if the full
  duration fits before its block ends (no truncated meetings). Pass `now` (tz-aware) to drop
  slots before `now + min_lead_minutes`; the cap is applied last, chronologically, so the
  earliest viable times win.

  Run it: `python scripts/mutual_availability.py --a '<json>' --b '<json>' --duration 30`
  (`--help` for all flags). Use when building or debugging the propose step.

### `scripts/booking.py` — the transition guard

- `can_transition(cur, nxt) -> bool` — legality over `proposed/confirmed/booked/rejected/
  expired`. Self-transitions are always legal (the idempotent no-op that makes replays safe);
  terminal states accept only their own self-loop.
- `apply_transition(cur, nxt) -> (state, changed)` — `changed=False` on a no-op so callers
  skip the write and any duplicate side effect; raises on an illegal move (a bug, not a replay).
- `confirm_slot(cur_state, confirmed_slot_id, requested_slot_id) -> (state, held, changed)` —
  enforces one confirmed booking per connection; same-slot re-confirm is a no-op, a different
  slot is a conflict.

  Run it: `python scripts/booking.py proposed confirmed` (exit 0 = allowed, 1 = illegal). Use
  when wiring a new transition or checking one is legal.

### Tests

`cd claude_skills/meeting-scheduler/scripts && python -m pytest -q` — 27 tests covering no
overlap, partial overlap, multi-block, within-set merging, timezone conversion, naive-datetime
rejection, duration-longer-than-window, exact-fit, min-lead filtering, max-slots cap across
blocks, granularity, and the full transition/idempotency/conflict matrix.

## Pitfalls this prevents

Mapped to pattern doc §9:

- **#9 (jobs stuck forever, no way out)** — the expiry reaper + explicit terminal states mean a
  proposal never wedges the connection; there's always a legal exit.
- **#7 (dedup written before the effect → user charged, never upgraded)** — `confirm_slot` and
  the claim-first booking check make a replayed calendar event a no-op instead of a double
  booking.
- **#1 (invented content burns trust)** — times are computed, never LLM-authored; the draft
  references fixed slots only.
- **§6.2 / §4.2 reliability lessons** — one-confirmed-booking-per-connection as a DB unique
  index, notifications that never break the transaction, new event types silent by default.

## References

- [../outreach-funnel/SKILL.md](../outreach-funnel/SKILL.md) — the funnel this loop extends;
  shared activity-event backbone and connection state.
- Pattern doc `.claude/patterns/market-entry-secrets.md` — §4.3 (scheduling), §6.2
  (idempotency/self-healing), §4.2 (event routing), §2 (grounding discipline the time-handling
  mirrors).
