# Scoring rubric — the three axes in detail

Deep-dive companion to `SKILL.md`. Provenance: MES `report-quality-loop`
(pattern doc §8). Scores are 0–100 per axis, judged per unit (one outreach draft
or one match slate).

## Scoring bands (per axis)

| Band | Range | Meaning |
|------|-------|---------|
| Excellent | 90–100 | Ship as-is. No actionable finding on this axis. |
| Good | 75–89 | Minor, optional improvement. Finding is advisory. |
| Weak | 50–74 | A concrete finding with a `recommended_change` is warranted. |
| Poor | 0–49 | Route to a human reviewer; hold auto-send. |

A **fidelity** score below the Poor threshold, or any positively-confirmed
fabrication from the deterministic claims check, is an automatic hold regardless
of the other two axes — a bloated but honest email is recoverable; a fabricated
one is not.

## The fairness rule (scope of judgement)

Score only against what the unit was actually asked to produce:

- **Outreach draft** — scope is `(partner, startup, intent)`. Grade relevance
  against *this recipient's* mandate, conciseness against the intent's expected
  length, fidelity against the partner row + startup intake only. Do not mark
  down for omitting anything outside the brief.
- **Match slate** — scope is the startup's *stated* needs (stage, sector, ask,
  geo). Grade against those; a partner type the startup didn't ask for being
  absent is not a defect.

Judging outside scope produces findings reviewers learn to ignore. Once the
digest is noise, the loop is dead — so the fairness rule is a trust-preservation
rule, not a nicety.

## Findings shape

Each finding is one actionable object. Keep ≤4 per unit, ranked by
`impact × confidence` (both 0–1), deduped by `theme`.

```json
{
  "axis": "relevance",
  "severity": "weak",
  "theme": "stage_mismatch_in_slate",
  "finding": "Partner X is a growth-stage fund; startup is pre-seed.",
  "recommended_change": "Drop Partner X (stage_mismatch); surface Partner Y from the dropped set.",
  "impact": 0.8,
  "confidence": 0.9
}
```

- `theme` is the dedupe key: identical themes across many units collapse into
  one upstream finding ("tighten the fidelity prompt"), not N per-unit repeats.
- `recommended_change` must be executable by a human without re-deriving the
  problem.
- The loop writes findings; it never applies `recommended_change`. Acceptance is
  a human action that spawns a ticket.

## Telemetry (counts-only)

Store *counts* per axis/theme (e.g. `unverified_claims: 2`,
`slop_markers: 0`), never the raw flagged customer text. Eval metadata often
rides alongside output across a trust boundary; raw flagged strings would leak
gated or PII-bearing content (pattern doc §2.3). Counts give you the dashboards
and thresholds without the leak.
