---
name: cost-controls
description: >-
  LLM and scrape/enrichment budget discipline for the Deal-flow Matchmaker —
  per-task model routing, prompt word-budgets instead of max_tokens, batched
  and capped external calls, an asymmetric-TTL cache, off-by-default cost-lever
  flags, timeouts with bounded retry, and a hard ceiling on any unauthenticated
  spend endpoint. Trigger this whenever you are about to call an LLM or a
  scraper/enrichment API, choose a model, set output length, add a Perplexity/
  Firecrawl/embedding call, cache an external result, add a cost or "quality"
  flag, or expose an anonymous endpoint that triggers LLM/scrape spend. Reach
  for it on any mention of model routing, token limits, rate limiting, caching
  TTLs, cost caps, or "why is our AI bill high".
allowed-tools: Bash, read, write, edit
---

# Cost Controls

Keeps the Deal-flow Matchmaker's LLM and external-API spend proportional to the
value of each match/outreach, without degrading quality. Provenance: MES's
per-section model routing, Firecrawl scrape cache, and prompt word-budget
conventions — pattern doc §7 (and the flag-ships-dark rule from §9).

## When to use this

Invoke before you:

- pick or wire up a model for a task (drafting, matching, re-ranking, judging);
- decide how to bound output length;
- add or modify an external call — Perplexity/web research, Firecrawl/scrape,
  embeddings, a partner-enrichment API;
- cache an external result, or wonder how long to keep it;
- add any cost or "quality" lever (a new flag);
- expose an endpoint that anonymous callers can hit which triggers LLM or
  scrape spend (e.g. website-prefill on the intake form);
- investigate a surprising AI/scraping bill.

## Core principles (the why)

**Spend should track value, and every lever should be reversible.** The bill
grows silently — a strong model reached by default, an output with no length
governor, an enrichment call fired per-item instead of once, a negative result
cached for a fortnight. Each of these is cheap to prevent up front and painful
to notice in an invoice. The rules below make cost a deliberate, visible choice.

**The cheap path is the default; escalation is an explicit act.** If code can
reach the strong model without asking, "cheap by default" stops being true.

**Ship every cost lever dark.** A flag that defaults *off* lets you eval the
change in shadow, then flip it per a rollout runbook — never as a surprise in
prod. MES gates every quality/cost flag behind a golden-eval harness first.

## Per-task model routing

Route routine work (drafting standard outreach, matching, cheap re-ranks) to a
cheap default model. Escalate to a stronger model **only** for high-value or
complex partners — a marquee corporate, a lead investor, a nuanced multi-fit
draft. Make the decision an explicit resolution order so escalation is visible:

```
per-task override  →  env default  →  cheap default
```

`resolve_model()` (below) implements exactly this. The task layer sets an
override when it has decided the partner warrants the strong model; an operator
can set an env default for a whole deployment; absent both, every task lands on
the cheap model. Never let a call reach the strong model implicitly — that is
how "cheap by default" quietly becomes "expensive by default".

## Controlling output length: word-budgets, not `max_tokens`

Do **not** cap synthesis with `max_tokens`. A token ceiling truncates
mid-sentence and ships a mangled outreach email or half a match rationale — the
customer-facing artefact is the thing you cut. Instead, put a **word budget in
the prompt** ("~150-250 words for a first-touch email; never exceed ~400") and
verify the model obeyed with `word_budget_ok()`. An over-budget draft is
regenerated or flagged for review — a deliberate, whole-output decision — never
silently sliced. (`max_tokens` is still fine as a runaway *safety* stop set far
above any real budget; it must never be the intended length control.)

## Batching and capping external calls

External research/enrichment is the other big line item. Three rules:

- **Batch into one pass.** One combined research/enrichment call per run, not
  one per partner or per section. MES does "ONE batched Perplexity pass
  regardless of chip count" for exactly this reason.
- **Cap the inputs.** Slice to the top-N candidates before enriching
  (`.slice(0, N)`), so a wide recall set can't fan out into N expensive calls.
- **Only escalate to expensive discovery when cheap results are insufficient.**
  Hit internal/datastore matches first; fire an external search *only if* fewer
  than N internal hits. Most runs never pay for discovery.

## Cache with asymmetric TTLs

Cache scrape/enrichment results, and count cache hits separately so you can see
the hit-rate that justifies the cache. TTLs are **deliberately asymmetric**:

- **Good result → long TTL** (default 14 days) — stable, no reason to re-pay.
- **Negative result (miss/error/empty) → short TTL** (default 1 day) — the
  source may just have been down; a long negative TTL would pin a partner as
  "unenrichable" for a fortnight over a transient blip.

`cache_ttl()` and `is_stale()` encode this. The staleness boundary is inclusive
(fresh up to and including the expiry instant) so the read path and any reaper
agree to the second.

## Every cost lever is an off-by-default flag

Model-routing changes, cache enablement, the semantic/discovery path, re-rank —
each ships behind a flag that defaults **off**. Enable per a rollout runbook
after an eval, ideally in shadow first (log what *would* happen). This is the
same discipline MES applies to all its quality flags; it makes any regression a
one-line rollback rather than a redeploy.

## Timeouts everywhere, with one bounded retry

Every external call gets an explicit timeout via an abort/cancel mechanism
(MES: Perplexity 60s, gateway 90s, embeddings 10s, polish 45s). A hung upstream
must not hang the run or rack up billed time. Allow **one** bounded retry on a
transient failure — more than one just multiplies spend on a genuinely-down
dependency; after that, fail loud and let the caller degrade gracefully.

## Hard ceiling on any unauthenticated spend endpoint

This is the expensive lesson (pattern doc §9 R5): MES's pre-auth
`scrape-company` prefill was an **anonymous cost amplifier** — no gate, no
ceiling, so an unauthenticated caller could trigger unbounded scrape/LLM spend.
Any endpoint an anonymous user can reach that triggers LLM or scrape cost needs:

- **rate limiting** (per IP and/or per session), and
- a **hard global ceiling** (a max spend/calls per window) that sheds load once
  hit — independent of the per-caller limit, so a distributed burst still can't
  run up the bill.

Prefer to require auth before any expensive step at all. If a pre-auth step is
genuinely needed (e.g. website prefill), it is the *most* important thing to
cap, not the least.

## Deterministic helpers (scripts/)

`scripts/cost_router.py` — pure, stdlib-only, importable and runnable as a CLI
(`python cost_router.py --help`):

- `resolve_model(task_override, env_default, cheap_default)` — the routing
  resolution order; blank/whitespace values count as unset so an empty env var
  can't beat the cheap default.
  CLI: `resolve-model --env-default <m> --cheap-default <m>`.
- `cache_ttl(result_ok, ok_ttl_s=14d, negative_ttl_s=1d)` — the asymmetric TTL.
  CLI: `cache-ttl --ok | --negative`.
- `is_stale(cached_at, ttl_s, now)` — inclusive-boundary staleness; future
  timestamps (clock skew) read as fresh, never as a reason to re-hit a source.
  CLI: `is-stale --cached-at <t> --ttl <s> --now <t>`.
- `word_budget_ok(text, max_words)` — inclusive word-budget check (with
  `count_words`). CLI: `word-budget --max-words <n> "<text>"` (exits non-zero
  when over budget, so it drops into a pre-send guard).

Run the tests: `cd claude_skills/cost-controls/scripts && python -m pytest -q`
(23 tests: every routing branch, ok-vs-negative TTL, the staleness boundary,
and word-budget pass/fail).

## Pitfalls this prevents

- **§9 R5 — anonymous cost amplifier.** Rate-limit + hard ceiling on any
  unauthenticated LLM/scrape endpoint.
- **§7 — `max_tokens` truncation.** Word-budgets govern length; token caps only
  act as a far-above-budget safety stop.
- **§7 — unbatched, uncapped external calls.** One batched pass, top-N inputs,
  discovery only when cheap hits fall short.
- **§7 — negatives cached too long.** Short negative TTL so a downed source
  retries within a day.
- **§9 (flag-ships-dark) — flags default off**, enabled per runbook after eval,
  so a cost regression is a rollback not a redeploy.

## References

None yet — the SKILL.md and `cost_router.py` docstrings carry the full detail.
Deep dives on the surrounding systems live in the sibling skills
(`matching-engine`, `quality-loop-and-eval`) and pattern doc §7 / §9.
