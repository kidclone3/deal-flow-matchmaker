---
name: outreach-funnel
description: >-
  Build the connection/outreach funnel for the Deal-flow Matchmaker — the
  activity-event pipeline that carries a startup↔partner connection from drafted
  → sent → replied → scheduled (plus declined/no_reply/failed). Use this whenever
  you are wiring a "request connection" / "contact partner" CTA, designing the
  outreach state machine or its event log, adding notification routing for funnel
  events, enforcing "one active outreach per (startup, partner)", handling
  reply/booking webhooks or callbacks, or building the reaper/retry that unsticks
  dead outreach jobs. Trigger it on phrases like "outreach funnel", "request
  connection", "deal-flow pipeline", "connection state machine", "notify on
  reply", "webhook dedup", or "stuck outreach".
allowed-tools: Bash, read, write, edit
---

# Outreach Funnel

The funnel is the backbone that turns a *match* into a *booked meeting*: one
auditable pipeline of state transitions, each writing an event row, each able to
route a notification. Provenance: `.claude/patterns/market-entry-secrets.md`
§4.1 (warm-intro → outreach engine), §4.2 (self-gating routing), §6.2
(idempotency & self-healing), and pain points §9 #7 and #9.

This skill owns the *funnel mechanics*. It does **not** own how outreach copy is
fact-checked — for the grounding prompt prohibitions and the claims verifier, use
the `grounding-and-verification` skill and link outreach drafting to it.

## When to use this

- Adding or reusing a "request connection" / "contact this partner" action on any
  partner card or match result.
- Designing the outreach lifecycle: the states, the legal transitions, the event
  log, and what's terminal.
- Routing notifications when a connection changes state (drafted, sent, replied,
  scheduled, declined).
- Enforcing that a startup can't open two live threads to the same partner.
- Handling an inbound reply/booking webhook or scheduler callback without
  double-processing on retries.
- Building the reaper that flips stuck outreach to `failed` and the retry that
  resumes it.

## Core principles (the why)

**Every state transition is an event row.** The funnel is modelled as an
append-only activity-event log, not a mutable `status` column you overwrite. MES
gets an auditable pipeline "for free" this way (§4.1): you can answer *when did
this go out, when did they reply, why was it declined* by reading the log. A bare
status column throws that history away and makes the notification trigger (below)
impossible to hang off cleanly. The deterministic rules for that log live in
`scripts/outreach_state_machine.py`.

**One entry point, not one handler per card.** MES mounts a single app-wide
request provider (`IntroRequestProvider`) exposing `requestIntro(target)` via
context, so every card's CTA opens the same flow. The pattern doc calls out that
this *closed the historic dead "Contact" button gap* — per-page wiring is how CTAs
silently rot into no-ops. Expose exactly one `requestConnection(target)` action;
every partner card, match-result row, and detail page calls it. There is one flow
to test, one place grounding is enforced, one place the uniqueness gate lives.

**Deterministic code owns state; the LLM only drafts the message.** The synthesis
model writes the personalised outreach body (grounded in real partner-row +
intake facts — defer depth to `grounding-and-verification`). It never decides
*what state the connection is in* or *whether a transition is legal*. Slot
selection and state are pure, tested functions — an LLM in the state loop would
make the pipeline lie about where a deal actually is.

**Notifications must never break the write.** Routing is best-effort telemetry
riding alongside the state change, not part of it. If Slack is down, the reply
still gets recorded.

## The funnel as an activity-event backbone

Model the connection lifecycle as a small state machine whose transitions each
append an `Event(state, label)` to a per-connection log:

```
drafted ──▶ sent ──▶ replied ──▶ scheduled   (terminal: success)
   │          │          │
   │          │          └────▶ declined     (terminal)
   │          ├────▶ no_reply                 (terminal: lapsed)
   │          └────▶ declined                 (terminal)
   ▼          ▼          ▼
 failed ◀─────┴──────────┘   (reaper set it; retry resumes: failed ──▶ drafted)
```

- A fresh outreach row is created already in `drafted` (an empty log *means*
  drafted), mirroring MES's "row pre-created" discipline.
- `scheduled`, `declined`, `no_reply` are **terminal** — no forward progress.
- `failed` is deliberately *not* terminal: the reaper flips a stuck connection to
  `failed`, and the retry affordance resumes it from a fresh `drafted`.

Persist each transition as its own row (`outreach_events`: connection_id,
event_type, resulting_state, actor, created_at). The current state is the last
event's state. A DB trigger on insert routes the notification (next section).

`grounded outreach drafting` slots in between `drafted` and `sent`: the draft is
generated referencing only real partner-row + intake facts, optionally
human-approved, then the approve/send action is the `drafted → sent` transition.

## Self-gating notification routing

Route funnel notifications through a data-driven table, exactly as MES routes
`activity_event`s (§4.2):

- A routing table keyed by `event_type` with columns like `channel_id`, `emoji`,
  `severity`, `enabled`.
- The routing trigger **returns early if the row is missing or `enabled = false`.**
  A brand-new event type seeds a **disabled** row and stays silent until an
  operator flips `enabled = true`. New signals are quiet by default — you opt into
  noise, you don't opt out of it. This is what stops a new transition type from
  spamming a channel the day it ships.
- Wrap the routing body so a failure is swallowed to a log, never the
  transaction (`exception when others → raise log` in the provenance codebase).
  A notification failure must not roll back the reply/booking that triggered it —
  see pain #11 for the opposite mistake (a blanket-swallow in a *critical-path*
  bootstrap trigger silently broke account creation, so swallow only here in the
  best-effort notifier, not in the write path itself).

Deeper Slack mechanics (signing, mrkdwn escaping, idempotent delivery) belong to
the `slack-notifications` skill if one exists; this skill only fixes *when* a
funnel event notifies and *that it never blocks the write*.

## Idempotency: one active outreach per (startup, partner)

Make "one live thread per (startup, partner)" a **datastore uniqueness
constraint**, not an application-level check-then-insert (which races). The
INSERT *is* the concurrency gate (§6.2):

- Build the key with `outreach_key(startup_id, partner_id)` — the single source
  of truth for how it's composed. Never hand-format it at call sites, or two
  spellings defeat the constraint.
- Back it with a partial unique index over *active* (non-terminal) outreach, so a
  finished thread doesn't block a legitimate future re-approach.
- On unique-violation, **return the race winner** (the existing connection) rather
  than erroring — two clicks on "request connection" should converge on one
  thread, not surface a 500.

## Claim-first webhook/callback ordering

Reply notifications and scheduler booking confirmations arrive as
webhooks/callbacks that *will* be retried. The ordering that keeps retries safe
(§6.1, and the mistake in pain #7):

1. Verify the signature on the raw body.
2. **Claim first, mark-processed only after success.** Do the state transition
   (and any side effect) first; record "processed" only once it succeeded. If you
   write the dedup marker *before* the work and the work then fails, the retry
   sees "already processed" and short-circuits — in MES's Stripe case (R2) the
   user was charged but never upgraded.
3. A duplicate delivery of an already-applied *terminal* transition must be a
   **no-op, not an error**. `apply()` handles this: re-applying `replied →
   scheduled` when already `scheduled` returns the log unchanged. A second
   "meeting booked" callback is harmless.

## Self-healing: reaper + retry, resume from artifact

Long-running steps (LLM drafting, scheduler round-trips) die mid-flight — plan
for it (§6.2, pain #9, §10 step 4):

- **Reaper cron:** flip any connection stuck in a non-terminal working state past
  a timeout to `failed`, so the UI stops showing a dead spinner and the retry
  path opens. MES's reports-stuck-forever bug (R3) was exactly the absence of
  this — poller gave up, UI rendered a blank shell, no retry button.
- **Retry affordance:** `failed → drafted` resumes the connection. Resume the
  *cheap* work from a cached artifact (the grounded research/context bundle,
  short TTL) rather than re-running the expensive matching/enrichment — the same
  resume-from-artifact pattern MES uses so a report retry doesn't re-pay for
  research.

## Deterministic helpers (scripts/)

### `scripts/outreach_state_machine.py`

The pure funnel rules — no datastore, no framework, stdlib only.

- `STATES`, `TERMINAL_STATES`, `INITIAL_STATE` — the vocabulary.
- `can_transition(cur, nxt) -> bool` — is this a legal edge? (unknown states
  never are).
- `apply(event_log, transition, label="") -> new_log` — validates against the
  *actual* current state, rejects illegal jumps with `IllegalTransition`, treats
  a terminal re-apply as a no-op, and never mutates its input.
- `current_state(event_log)` / `is_terminal(state)`.
- `outreach_key(startup_id, partner_id)` — the stable uniqueness-gate key.

Run it as a CLI to sanity-check a lifecycle or generate a key:

```
python scripts/outreach_state_machine.py --path drafted sent replied scheduled
python scripts/outreach_state_machine.py --key startup_42 partner_7
python scripts/outreach_state_machine.py --states
```

Use it when defining or reviewing the funnel: encode your intended transitions in
`_TRANSITIONS`, then let the tests assert the legal path, illegal jumps, and
idempotent re-apply. Run the tests with
`cd scripts && python -m pytest -q` (15 cases).

## Pitfalls this prevents

- **#7 — webhook dedup written before the work.** Claim-first ordering +
  idempotent terminal re-apply keep retried reply/booking callbacks safe: no
  charge-without-upgrade equivalent, no double-booked meeting.
- **#9 — jobs stuck forever.** Reaper → `failed` + a `failed → drafted` retry that
  resumes from a cached artifact means a dead isolate never leaves a connection
  spinning with no way out.
- **Dead CTAs (§4.1).** A single app-wide `requestConnection(target)` entry point
  means every partner card reuses one tested flow, closing the "dead Contact
  button" gap by construction.
- **#11 — blanket exception-swallow in a critical trigger.** Swallow only in the
  best-effort *notifier*; never in the state-write path — a silently failed write
  is a broken pipeline that looks healthy.

## References

- Pattern doc: `.claude/patterns/market-entry-secrets.md` §4.1, §4.2, §6.1, §6.2,
  §9 (#7, #9, #11), §10 step 4.
- Sibling skills: `grounding-and-verification` (outreach copy fact-checking),
  `matching-engine` (produces the match a connection is requested against),
  `entity-data-model` (the `partners`/`startups` rows outreach references).
