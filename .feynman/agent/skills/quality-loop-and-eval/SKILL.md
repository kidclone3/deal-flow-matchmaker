---
name: quality-loop-and-eval
description: >-
  How the Deal-flow Matchmaker keeps trust high as volume grows: an automated
  quality loop that scores every outreach draft and match slate on three axes
  (relevance, conciseness, fidelity), a fail-loud guard against blank outputs,
  and a golden-eval harness that validates any new quality gate in shadow mode
  before it can block. Use this whenever you generate, review, or ship LLM
  output in the matchmaker — drafting outreach emails, ranking a match slate,
  adding a quality/hallucination gate, wiring a Slack review digest, or deciding
  whether a "completed" result is actually complete. Trigger on phrases like
  "score this draft", "is this match slate good", "quality loop", "eval
  harness", "shadow mode", "why did this ship blank", "review before send".
allowed-tools: Bash, read, write, edit
---

# Quality loop & eval (Deal-flow Matchmaker)

An automated eval layer over the two things the matchmaker produces — **match
slates** (are these the right partners?) and **outreach drafts** (is this email
grounded and tight?). It scores, ranks findings, surfaces low-scorers to a
human, and never edits or ships anything itself. Provenance: MES's
`report-quality-loop` and its slop detectors — pattern doc §8, §2.3, and §9
pain point #3.

## When to use this

- Before an outreach draft or match slate reaches a human reviewer or a send.
- When adding any new quality/hallucination/relevance gate — this skill owns the
  discipline for rolling it out safely (shadow → block).
- When a "completed" output looks thin or a section is blank and you need to
  decide whether it is shippable.
- When building or changing the Slack review digest, the findings ranking, or
  the accept/reject → ticket flow.

## Core principles (the why)

**The loop proposes; a human disposes.** The quality loop scores output and
writes findings — it never edits a draft, never re-ranks a slate in place, never
ships code or an email. MES's loop is propose-only for a reason: an autonomous
"fixer" compounds its own mistakes silently and no human ever sees the drift. A
proposal that a person accepts (or rejects) keeps a human in the trust loop and
gives you an audit trail. Accepted findings flow to tickets; nothing changes
without that hop.

**Judge only against what was actually asked for (the fairness rule).** MES
scores a report only against the sections its tier is entitled to — grading a
free report for missing enterprise sections would be noise. Your analogue: score
an outreach draft against *its own brief* (this partner, this startup, this
intent), and score a match slate against the startup's *stated* needs. Don't
penalise a seed-stage intro email for not discussing a Series-C term sheet
nobody asked about. A judge that marks down output for absent things that were
never in scope produces findings a human learns to ignore — and once reviewers
ignore the digest, the loop is dead.

**Fail loud on empty output.** A "completed" result can quietly contain a blank
section (`{content: "", visible: false}`) — MES shipped ~5% blank sections to
paying users this way (pain point #3). Silence is the worst failure mode: the
customer's core deliverable is simply absent and nobody noticed. Detect blanks
explicitly, retry once on a fallback model, and if it is still empty, **surface
the gap** — badge it, hold the send, tell the reviewer — rather than letting an
empty string sail through as "done".

**A new gate earns the right to block by proving itself in shadow.** Every
quality flag MES enables is validated against a golden-eval set first and ships
behind an off-by-default flag. A gate that has only ever run in your head has an
unknown false-positive rate; turn it on as a blocker and it will reject good
drafts on day one and destroy reviewer trust. Run it in shadow (log what it
*would* flag, act on nothing), measure against goldens, then flip to blocking.

## The three scoring axes (0–100)

Score every unit of output — each **outreach draft** and each **match slate** —
on three axes. Keep them independent; a draft can be perfectly grounded yet
bloated, or tight yet aimed at the wrong partner.

| Axis | Question for a match slate | Question for an outreach draft |
|------|----------------------------|-------------------------------|
| **Relevance** | Are these the *right* partners for this startup's stage, sector, and ask? | Does the email speak to *this* recipient's actual mandate/challenge? |
| **Conciseness** | Is the slate free of padding — no near-duplicate partners, no filler entries to hit a count? | Is the email tight — no throat-clearing, no repetition, respects the reader's time? |
| **Fidelity** | Does every match trace to a real partner row, with an honest `reasons[]`? | Is every claim grounded in the partner row + startup intake — no invented mutual connections, portfolio facts, or figures? |

Fidelity is the one that ends careers if it slips: an outreach email that
fabricates "I saw you led the Acme round" burns the sponsor's credibility in one
send. The deterministic claims check (owned by the grounding skill) feeds this
axis; treat any positively-confirmed fabrication as an automatic fidelity floor.

## Producing findings (ranked, deduped, ≤4)

The loop turns scores into a short, actionable list — not a wall of nitpicks.

- **Cap at ~4 findings per unit.** A reviewer acts on four concrete things; they
  skim forty and act on zero.
- **Every finding carries a concrete `recommended_change`** — not "improve
  relevance" but "drop Partner X (growth-stage fund, startup is pre-seed →
  `stage_mismatch`) and surface Partner Y from the dropped set." A finding a
  human can act on without re-deriving it.
- **Rank by `impact × confidence`.** Surface the high-impact, high-confidence
  items first; a low-confidence guess about a minor phrasing issue sits last or
  is dropped.
- **Dedupe recurring themes.** If six drafts this week all over-claim about
  portfolio fit, that is *one* theme finding ("outreach over-claims partner
  portfolio overlap — tighten the fidelity prompt"), not six. Themes are what a
  human actually fixes upstream; repeated identical findings are noise.
- **Route low-scorers to a human.** Anything below the review threshold on any
  axis goes to the Slack digest with Accept/Reject; accepted findings become
  tickets. The loop stops there — it does not apply the change.

## Fail-loud on empty / missing output

Before any output is called "complete":

1. Run `has_empty_sections(...)` (see below) over every section/slate the unit
   was supposed to produce.
2. On a blank, **retry once on a fallback model** — transient generation
   failures are common on long LLM jobs and one retry recovers most.
3. If still blank, surface it: hold the send, badge the unit `incomplete`, and
   put the missing section in the reviewer's queue. Never emit `{content: ""}`
   as if it were finished output.

Pair this with `detect_slop(...)` as the cheap pre-send tripwire: an unfilled
`{{first_name}}`, a stray `[INSERT ...]`, or an "As an AI..." leak means the
draft is not ready for a human's eyes, let alone a recipient's.

## The golden-eval harness (shadow before block)

Keep a small, curated set of **golden units** — real (synthetic-data) match
slates and outreach drafts with a known-good human verdict. Any new gate runs
against the goldens first:

- **Shadow mode:** the gate logs what it *would* flag/block; it acts on nothing.
  Compare its verdicts to the goldens to measure false-positive and
  false-negative rates.
- **Promotion criterion:** only flip a gate from advisory to blocking once its
  false-positive rate on the goldens is low enough that reviewers will trust it.
- **Off-by-default flag:** ship every gate dark behind a flag and enable per a
  rollout runbook — never in the same change that adds it.

This is how you add fidelity/relevance gates over time without ever regressing
into a system that blocks good output.

## Deterministic helpers (scripts/)

**`scripts/slop_detector.py`** — the cheap, exact pre-send guard. The LLM judge
handles nuance; this handles the things that must be caught every time.

- `detect_slop(text) -> list[SlopMatch]` — case-insensitive scan for tell-tale
  LLM slop and placeholders (`as an ai`, `[insert`, `lorem ipsum`, `tbd`,
  `placeholder`, `<name>`, `todo`, and unfilled `{{...}}` merge fields),
  returning each marker with its matched text and character position. `has_slop`
  is the boolean convenience.
- `has_empty_sections(sections) -> list[str]` — the fail-loud check: returns the
  identifiers of any blank/whitespace-only sections. Accepts a `{name: content}`
  dict, a list of `{"name", "content"}` dicts (the per-section shape), or
  `(name, content)` pairs. An empty return means every section has real content.

CLI (scan a draft, exit 1 on any hit — usable as a pre-send gate in a pipeline):

```
python scripts/slop_detector.py draft.txt
echo "Hi {{name}}" | python scripts/slop_detector.py --json
```

Run the tests before relying on it:
`cd scripts && python -m pytest -q` (all 21 must pass).

## Pitfalls this prevents

- **§9 #3 — silent per-section failures.** `has_empty_sections` + retry-once +
  surface-the-gap turns a silently-blank deliverable into a loud, held one.
- **§8 / §2.3 — an eval layer that leaks or over-reaches.** Propose-only +
  counts-only telemetry (store *counts* of findings, not raw flagged customer
  text, so eval metadata can't smuggle content past a trust boundary) keeps the
  loop safe to run at volume.
- **Reviewer fatigue → dead loop.** The fairness rule, the ≤4-findings cap, theme
  dedupe, and `impact × confidence` ranking keep the digest signal-dense so
  humans keep acting on it.
- **A new gate rejecting good output on day one.** The golden-eval + shadow-mode
  discipline means no gate blocks until its false-positive rate is measured.
- **Slop reaching a real recipient.** `detect_slop` is the deterministic floor
  under the LLM judge.

## References

- `references/scoring-rubric.md` — the three axes broken out into scoring bands,
  the fairness-scope rule in detail, and the findings JSON shape
  (`recommended_change`, `impact`, `confidence`, theme key).
