---
name: grounding-and-verification
description: >-
  The trust backbone for the Deal-flow Matchmaker. Use this whenever you write
  or review a prompt that synthesises outreach emails, match rationales, or any
  LLM-generated text that will reach a real corporation, university, research
  institution, or investor — and before wiring the post-generation claims
  verifier or its telemetry. Trigger it on phrases like "draft the outreach",
  "synthesis prompt", "did the model make this up", "claims verifier", "shadow
  mode", "hallucination check", "ground the email", or "what do we log about
  flagged claims". Its job: every fact in generated output must trace to the
  partner row or the startup's own intake — nothing invented.
allowed-tools: Bash, read, write, edit
---

# Grounding & Verification

The one discipline to copy from Market Entry Secrets before anything else. The
matchmaker's output is outreach to real people at real organisations; a single
fabricated "I saw you led the Acme Growth Fund round" burns the sponsor's
credibility permanently. Provenance for everything here: pattern doc
`.claude/patterns/market-entry-secrets.md` §0 (why this comes first), §2.1–2.3
(the three mechanisms), and §9 pain points #3 and #4.

## When to use this

- Writing or editing **any synthesis prompt** — outreach draft, match reason,
  meeting-request message, summary of a partner.
- Building or changing the **post-generation claims verifier** (the two stages
  below) or deciding what its **telemetry** records.
- Reviewing generated text and asking "is this real, or did the model invent
  it?"
- Planning the **rollout** of a new quality/grounding check (shadow → blocking).

If the text never leaves the server as a fact addressed to a real party (pure
internal scoring, UI chrome), you don't need the verifier — but you still want
the prompt prohibitions in §1 anywhere an LLM writes prose.

## Core principles (the why)

**Never invent an entity or a figure.** MES's entire reason to exist is "every
recommendation traces to a real directory row." For a matchmaker the stakes are
higher: the output is addressed *to* the entity it describes. The corporate
innovation lead reading your email knows their own portfolio — a fabricated
mutual connection or a wrong funding figure is caught instantly and reads as
either incompetence or a scam. Grounding is not a quality nicety here; it is the
product's licence to operate.

**The LLM decides prose; deterministic code checks facts.** Models are fluent
and confidently wrong. So we bracket generation with two guards a model can't
talk its way past: hard prohibitions *going in*, and an exact verifier *coming
out* whose first stage is plain string/number matching (no model in the loop).

**Fail closed, but ship dark.** A verifier that's too aggressive will nuke good
content and erode trust in the tool; one that's too lax passes fabrications.
Resolve the tension with time, not guesswork: run in **shadow mode** first
(log, don't act), tune the false-positive rate against real output, and only
flip to blocking once a golden-eval gate says it's safe.

**Be deliberate about what leaves the trusted boundary.** Verifier telemetry is
counts, never the raw flagged strings — because that metadata can ride past a
trust or tier boundary and leak exactly the gated/private content you were
protecting.

## 1. Prompt-level prohibitions (embed verbatim)

Every synthesis prompt must hard-forbid invention. Paste this block, adapted
only in its noun list, into each prompt that generates outreach or rationale
text:

> Use ONLY facts present in the PARTNER RECORD and the STARTUP INTAKE provided
> below. Do NOT invent specific figures, funding amounts, percentages, program
> names, fund names, portfolio companies, named clients, past deals, mutual
> connections, or eligibility criteria. NEVER claim a relationship, investment,
> partnership, or past interaction that is not explicitly stated in the inputs.
> Use ONLY URLs copied verbatim from the inputs — never invent, guess, shorten,
> or use a placeholder link. If a fact you'd like to state is not in the inputs,
> omit it rather than approximate it.

Two rules that make the prohibition enforceable rather than decorative:

- **Give the model a bounded corpus and label it.** The "source corpus" for one
  draft is the concatenation of the partner row's fields + the startup's intake
  + any explicitly cited research passages. The verifier (§2) checks output
  against *exactly* this text, so the prompt and the verifier must agree on
  what the inputs are.
- **Word-budget, don't token-cap.** Control length with prompt instructions
  ("~120–180 words"), not a hard `max_tokens` — a mid-sentence truncation is
  itself a kind of ungrounded, broken output.

## 2. The two-stage claims verifier

A post-generation check that runs on every draft before it can be sent.

### Stage 1 — deterministic (no model)

`scripts/claims_verifier.py`. Cheap, exact, and deliberately over-eager. It
extracts two claim kinds from the output and checks each against the corpus:

1. **Numerals** — money/percent/magnitude figures must appear in the corpus
   within a **rounding tolerance** (so "1.2 million" over a source of
   "1,150,000" is fine — that's rounding, not invention).
2. **Multi-word proper nouns** — company/fund/program names must resolve to a
   normalised substring of the corpus.

Before extracting, it strips **non-factual digits and text** — citation markers
like `[3]`, URLs, and code spans — so a footnote number or a URL path is never
mistaken for a claim. It returns a structured `VerificationResult` of flagged
claims plus counts, and — importantly — **holds no copy of the corpus** (§2.3).

Stage 1 is allowed false positives (a real name it can't find, an odd
number): stage 2 clears them. What it must not do is miss a fabrication, so it
errs toward flagging.

### Stage 2 — LLM adjudication (only for flagged items)

Only the items stage 1 flagged go to a cheap LLM judge. The safety design is
the whole point:

- **Batched** — flagged claims go in batches so one malformed batch doesn't
  void the verdict on the rest.
- **Fail closed** — only a *positively confirmed* fabrication triggers a
  rewrite. If the judge is unavailable or unsure, the flag stays advisory
  (logged, maybe badged) rather than nuking content that's probably fine. The
  expensive mistake is deleting a good draft, so the default on uncertainty is
  "keep, but mark".
- **Bounded regeneration** — regenerate the offending section at most 3 times.
  If a claim still can't be grounded, badge the output `unverified` and move
  on. Never loop forever chasing a claim the model won't drop.

### Rollout: shadow mode → blocking

New grounding checks ship **dark**. In shadow mode the verifier runs and logs
what it *would* have flagged/rewritten, but takes no action. You watch the
false-positive rate on real drafts, tune tolerances and the proper-noun
heuristics, and only flip the blocking flag once a **golden-eval** set of
known-good and known-fabricated drafts passes. Skipping shadow mode means
discovering your false-positive rate in production, on live outreach.

## 3. Telemetry: counts only

Persist only **counts** of unverified claims per draft/section
(`VerificationResult.counts()`), never the raw flagged strings. The reason is
concrete: this metadata travels with the record and can cross a trust or tier
boundary (into a client payload, a shared link, an analytics table). A raw
flagged string is a verbatim excerpt of possibly-gated or private content —
storing it there re-leaks the very thing grounding protects. Counts tell you
"section X had 2 unverified numerals" without ever restating them.

## Deterministic helpers (scripts/)

- **`claims_verifier.py`** — stage 1 of the verifier.
  `verify_claims(output_text, source_corpus) -> VerificationResult`. Run it in
  the generation pipeline on every draft, and as a CLI to spot-check output
  during tuning:
  ```
  python claims_verifier.py draft.txt corpus.txt        # human-readable
  python claims_verifier.py draft.txt corpus.txt --json  # for logging
  ```
  Exits non-zero when anything is flagged, so it can gate a shell/CI step. Use
  `.counts()` for anything you persist; use `.flagged` only inside the trusted
  pipeline (e.g. to build the stage-2 batch). Tests:
  `cd scripts && python -m pytest -q` (6 tests: clean output, hallucinated
  figure, hallucinated name, citation/URL/code stripping, rounding tolerance,
  counts-only telemetry).

## Pitfalls this prevents

- **#3 Silent per-section failures.** MES shipped "completed" reports with
  blank sections because per-section failures were swallowed. The verifier is
  also a *presence* check: a section that generated nothing has nothing to
  verify — track that as loudly as a fabrication. Fail loud, retry once on a
  fallback model, surface the gap; never let an empty deliverable ship quietly.
- **#4 Leaking sensitive content past a boundary.** Storing raw flagged strings
  as telemetry re-exposes private/gated text the same way MES's PII findings
  did. Counts-only keeps the excerpt inside the server.
- **Fabrications reaching a real recipient** (§0, §2). The prohibitions +
  verifier are what stop "I saw you led the Acme round" going out under the
  sponsor's name.

## References

- Pattern doc §2.1 (prompt prohibitions), §2.2 (two-stage verifier), §2.3
  (counts-only telemetry), §0 (why grounding is the first thing to copy), §9
  #3/#4 (the paid-for failures).
- Related skills in this set: the matching engine (produces the `reasons[]`
  that become grounded outreach facts) and the quality loop (scores fidelity /
  slop over the drafts this verifier clears).
