---
name: matching-engine
description: >
  Build the Deal-flow Matchmaker's matching engine — how to match a startup's
  profile to partner rows (corporations, universities, research institutions,
  investors) using two-path recall, a pure explainable deterministic scorer,
  named exclusion gates, and a bounded optional LLM re-rank. Trigger this
  whenever you are writing or reviewing partner/startup matching, candidate
  recall, ranking or scoring, "why was this partner suggested" explanations,
  tag/vocabulary coverage, or wiring an LLM into a ranking loop. If the words
  match, recall, score, rank, shortlist, candidate slate, array-overlap, or
  re-rank appear, use this skill.
allowed-tools: Bash, read, write, edit
---

# Matching Engine (Deal-flow Matchmaker)

How to recall and rank partner candidates for a startup so the result is wide
in coverage, deterministic in order, and explainable on every row. Provenance:
the MES matcher (`generate-report/matchScoring.ts`, `scoreRelevance.ts`,
`matchRerank.ts`, `semanticMatch.ts`) — see pattern doc §1 (1.1–1.5), §3.1, and
§9 pain points #1 and #10.

## When to use this

Reach for this skill before you write any code that turns a startup profile into
a list of partners: recall queries, the scorer, exclusion logic, the results
slate, or any LLM step that reorders candidates. Also use it when reviewing such
code, when a match slate comes back empty or wrong, or when someone asks "why did
we surface (or drop) this partner?"

## Core principles (the why)

**Semantic boosts recall; deterministic governs order.** The two jobs are
separate. Widening the candidate pool (so you don't miss a good partner whose
tags don't literally match) is a *recall* problem an embedding model is good at.
Deciding the final ranking is a *trust* problem — it must be reproducible,
explainable, and testable, so a pure deterministic scorer owns it. Letting the
embedding model rank directly gives you an order you can't explain to a founder
or reproduce in a test.

**Every match carries its reasons.** For a matchmaker whose output is a grounded
outreach email, `reasons[]` is not decoration — it's the raw material for
"matched because you're a Series-A fintech and they lead ANZ fintech deals at
your check size." A score with no reasons is unusable downstream.

**Drops are named, never silent.** When a candidate is excluded, record *why*
(`stage_mismatch`, `sector_out_of_thesis`, `geo_out_of_mandate`). A silent
`.filter()` is undebuggable and can't be surfaced to the user. This is the single
refactor MES got the most value from.

**The vocabulary is closed and coverage-tested.** Array-overlap matching fails
*silently* — a tag that exists in zero partner rows just matches nothing, no
error. This was MES's #1 recurring bug (pattern §9.1). The defence is a closed,
tested tag vocabulary plus a CI check that every need's tags hit ≥1 partner row.

## The matching pipeline

```
startup needs
   │
   ├─ Path A: structured array-overlap recall  (cheap, precise, explainable)
   ├─ Path B: semantic recall (optional)        (widens the pool; recall only)
   │
   └─▶ union  ──▶  deterministic scorer (pure, reasons[])  ──▶  ordered slate
                        │
                        ├─ named exclusion gates (stage/sector/geo)
                        └─ optional bounded LLM re-rank (drop-only, floored)
```

### 1. Two-path recall

**Path A — structured / array-overlap.** Each partner row carries parallel tag
arrays (`sector_tags[]`, `capability_tags[]`, plus type-specific ones like
`stage_focus[]` for investors, `research_domains[]` for universities). A
startup's needs become a tag set, and recall is array-overlap / array-contains
composition:

```
sector_tags overlaps {slug}      # one element per clause — commas break OR parsing
sector_agnostic = true           # wildcard opt-in row
capability_tags contains {tag}
location matches ~ city          # fuzzy, but ANCHOR it (see pitfall #10)
```

Match on **stable IDs, not display labels.** Keep a `need_id -> [tags]` map
(the equivalent of MES's `GOAL_SERVICE_TAGS_BY_ID`) so a UI label rename can't
break matching. Human-readable labels drift; IDs don't.

**Path B — semantic (add only if Path A recall proves insufficient).** Embed the
startup profile, vector-search the partner index, take a generous `match_count`
with a low threshold. Its *only* job is to add candidates Path A missed. It does
not rank.

**Union, then re-rank.** Merge both candidate sets and hand the whole pool to the
deterministic scorer. The embedding never decides order.

### 2. The scorer — `scripts/match_scoring.py`

A pure `score_match(candidate, needs) -> {score, reasons[]}`:

- **Diminishing returns on breadth** — matching 5 sectors is worth less than 5×
  matching 1, so nobody games the score by tagging every sector.
- **Specialist bonus** — a partner focused on exactly your sector beats a
  scattershot generalist; a `sector_agnostic` wildcard earns only a fraction of
  that bonus (it opted into everything, so the signal is weaker).
- **Capped freshness delta** — stale records lose a little, fresh ones gain a
  little (±1.5, neutral at a mid data-health score), but freshness can never
  outweigh genuine fit.
- **`reasons[]` on every candidate**, including poor matches.

`rank()` sorts descending with a deterministic id tie-break, so the same input
always yields the same slate.

### 3. Named exclusion gates

Apply hard eligibility gates *after* scoring, and record a named reason for each
drop rather than filtering silently:

| Gate | Fires when |
|------|-----------|
| `stage_mismatch` | seed startup routed to a growth-only fund |
| `sector_out_of_thesis` | partner's thesis excludes the startup's sector |
| `geo_out_of_mandate` | outside the partner's geographic mandate |

Keep gates as small pure predicates so they're testable and so you can report
"we found this partner but excluded them because …".

### 4. Optional bounded LLM re-rank

If you add an LLM curation pass, keep it off by default and bound it hard — this
is the only safe way to put an LLM in a ranking loop (pattern §1.5):

- **Drop-only** — the LLM may remove obvious mismatches; it cannot add, reorder,
  or invent partners.
- **Floor-guarded** — never drop below `MIN_KEEP` (restore best-scored dropped
  rows if it over-prunes).
- **Fail-open** — unparseable output means zero drops; the deterministic order
  stands.
- The prompt says *"When unsure, KEEP."*

The deterministic system is the source of truth; the LLM can only make the safe
mistake.

## Deterministic helpers (scripts/)

Run these with `python -m pytest -q` from `scripts/`. Both are stdlib-only,
importable, and runnable as CLIs (`--help`).

- **`match_scoring.py`** — the pure scorer above. `score_match(candidate, needs)`
  and `rank(candidates, needs)`. CLI: `python match_scoring.py slate.json`
  (JSON `{"needs": {...}, "candidates": [...]}`) prints the ranked slate with
  reasons; `--json` for machine output. Use it as the ranking core and as a
  reference for porting into your runtime.

- **`coverage_check.py`** — the dead-tag gate (the `countGoalTagHits` lesson).
  `find_dead_tags(need_tag_map, present_tags)` returns tags that occur in zero
  partner rows; `coverage_report(...)` also flags *starved needs* whose tags are
  all dead. CLI: `python coverage_check.py coverage.json` exits nonzero if any
  tag is dead — wire it into CI so vocabulary drift fails the build instead of
  silently shipping empty slates.

## Pitfalls this prevents

- **§9 #1 — tag/label vocabulary drift → silent empty matches.** ID-based
  matching, a closed vocabulary, and `coverage_check.py` asserting every tag hits
  ≥1 row. This is the failure mode that shipped empty sections to paying users.
- **§9 #10 — fuzzy `ilike` false matches** (leads `industry ~ '%AI%'` matched
  "Airlines/Aviation"). Prefer tag arrays; anchor any fuzzy location/text match.
- **Unexplainable / non-reproducible ranking** — the pure scorer with a
  deterministic tie-break and `reasons[]` on every row.
- **Silent candidate drops** — named exclusion gates instead of `.filter()`.
- **An LLM hallucinating partners into the slate** — the drop-only, floor-guarded,
  fail-open re-rank contract.

## References

- `references/scoring-and-gates.md` — the scoring maths (diminishing/specialist/
  freshness), the exclusion-gate catalogue, and the LLM re-rank contract in
  depth, with the MES provenance for each choice.
