# Scoring, gates & LLM re-rank — deep dive

Companion to `../SKILL.md`. The maths and contracts below are implemented in
`../scripts/match_scoring.py` and mirror MES's `matchScoring.ts` /
`scoreRelevance.ts` / `matchRerank.ts` (pattern doc §1.3–1.5).

## The scoring formula

For one candidate against a startup's needs:

```
score = sector_score + capability_score + specialist_bonus + freshness_delta
```

### Sector / capability score — diminishing returns

```
sector_score     = SECTOR_UNIT     * diminishing(n_sector_hits)
capability_score = CAPABILITY_UNIT * diminishing(n_capability_hits)
```

`diminishing(n)` is the harmonic partial sum `1 + 1/2 + 1/3 + … + 1/n`
(`diminishing(0) = 0`). Marginal value shrinks with each extra match:

| n | diminishing(n) | marginal |
|---|----------------|----------|
| 1 | 1.000 | — |
| 2 | 1.500 | 0.500 |
| 3 | 1.833 | 0.333 |
| 4 | 2.083 | 0.250 |
| 5 | 2.283 | 0.200 |

**Why:** a partner tagged with 20 sectors that happens to include yours is not a
better match than one focused on your sector. Linear scoring rewards tag-spam;
diminishing returns neutralises it.

### Specialist bonus

```
focus = matched_sectors / total_candidate_sectors        # 0..1
bonus = SPECIALIST_WEIGHT * focus
if sector_agnostic: bonus *= WILDCARD_FOCUS_FACTOR        # a wildcard earns less
```

**Why:** `focus` is high when the partner's own tag list is *about* your sector,
low when your sector is one of many. A `sector_agnostic` wildcard opted into
every sector, so its "focus" is not real signal — it earns a fraction of the
bonus and can never outrank a genuine specialist.

### Freshness delta (capped, neutral at mid health)

```
freshness_delta = clamp((data_health - NEUTRAL) / SCALE * CAP, -CAP, +CAP)
```

With `NEUTRAL = 50`, `SCALE = 50`, `CAP = 1.5`: health 50 → 0, health 100 →
+1.5, health 0 → −1.5, missing → 0. **Why capped and neutral-at-mid:** stale
records should decay in ranking but must never dominate real fit, and a *missing*
health signal must be neutral, not a penalty (absence of evidence isn't evidence
of staleness).

## Reasons

`reasons[]` is populated on every candidate, including non-matches
("No direct sector overlap"). Downstream, the grounded-outreach step turns these
into first-person copy — so a reason must be a true, sourced statement, never a
guess. A ranked row with an empty `reasons[]` is a bug.

## Exclusion gates

Gates run *after* scoring and drop candidates with a **named reason**, never a
bare filter. Model each as a pure predicate `gate(candidate, needs) -> reason | None`:

| Reason | Predicate sketch |
|--------|------------------|
| `stage_mismatch` | startup stage not in the investor's `stage_focus[]` |
| `sector_out_of_thesis` | startup sector explicitly excluded by the partner's thesis |
| `geo_out_of_mandate` | startup region outside the partner's geographic mandate |

Return the excluded rows *with* their reason alongside the surfaced slate, so the
funnel can log them and, where useful, tell the founder why a partner wasn't
suggested. Silent drops are undebuggable — the whole point of the naming.

## The bounded LLM re-rank contract

Off by default (an env flag). When enabled it sends the scored slate + startup
profile to one cheap LLM call, and obeys four rails:

1. **Drop-only.** The LLM returns ids to remove. It cannot add, reorder, or name
   a partner not already in the slate. Reordering stays with the deterministic
   scorer.
2. **Floor-guarded.** If drops would leave fewer than `MIN_KEEP` (e.g. 3),
   restore the highest-scored dropped rows until the floor is met.
3. **Fail-open.** Unparseable or missing output ⇒ zero drops; the deterministic
   order stands unchanged.
4. **"When unsure, KEEP."** The prompt biases toward retention, so the LLM only
   makes the safe mistake (keeping a marginal match), never the dangerous one
   (dropping a good match or inventing a bad one).

The invariant: the deterministic system is the source of truth; the LLM is a
bounded filter layered on top, and its worst-case behaviour degrades to "no
effect", never to "wrong or fabricated slate".
