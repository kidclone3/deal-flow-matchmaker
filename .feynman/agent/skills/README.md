# Deal-flow Matchmaker — skills library

Eight stack-agnostic Claude skills for building the **Deal-flow Matchmaker**: an LLM-native
platform that matches startups to corporations, universities, research institutions, and
investment funds, drafts grounded personalised outreach, and auto-schedules meetings.

Distilled from the hard-won patterns in
[`../.claude/patterns/market-entry-secrets.md`](../.claude/patterns/market-entry-secrets.md) —
which reverse-engineers the Market Entry Secrets platform (~70% of the same core machine) and,
more valuably, catalogues the mistakes it already paid for. Each skill carries the "why", not
just the "what", and bundles **real, `pytest`-verified Python** for every piece that must be
deterministic — the LLM decides, the Python computes.

## The skills

| Skill | Owns | Deterministic scripts |
|-------|------|-----------------------|
| [`matching-engine`](matching-engine/SKILL.md) | Two-path recall + pure explainable re-rank + named exclusion gates + bounded LLM re-rank | `match_scoring.py`, `coverage_check.py` |
| [`grounding-and-verification`](grounding-and-verification/SKILL.md) | Anti-hallucination: prompt prohibitions + two-stage claims verifier + shadow-mode rollout | `claims_verifier.py` |
| [`entity-data-model`](entity-data-model/SKILL.md) | Typed `partners` table, `startups` intake, day-one canonical taxonomy, optional RAG layer | `taxonomy_validator.py` |
| [`outreach-funnel`](outreach-funnel/SKILL.md) | Activity-event backbone, connection state machine, self-gating notifications, idempotency | `outreach_state_machine.py` |
| [`meeting-scheduler`](meeting-scheduler/SKILL.md) | The net-new differentiator: mutual-availability + booking state machine (LLM drafts text, code owns slots) | `mutual_availability.py`, `booking.py` |
| [`quality-loop-and-eval`](quality-loop-and-eval/SKILL.md) | Propose-only 3-axis scoring of drafts/slates, fail-loud on empty output, golden-eval harness | `slop_detector.py` |
| [`security-and-pii`](security-and-pii/SKILL.md) | Access-control-everywhere, server-side entitlements, PII discipline, GDPR erasure from day one | `pii_scan.py` |
| [`cost-controls`](cost-controls/SKILL.md) | Model routing, word-budgets, batching, asymmetric-TTL cache, rate-limiting unauth spend | `cost_router.py` |

## Suggested build order (pattern doc §10)

1. **`entity-data-model`** — data model + closed, tested tag vocabulary first. Everything else
   matches against it, and retrofitting the canonical taxonomy is a large painful migration.
2. **`matching-engine`** — array-overlap recall → pure scorer with `reasons[]` → named gates.
   Add the semantic path only if array-overlap recall proves insufficient.
3. **`grounding-and-verification`** — prompt prohibitions + claims verifier in **shadow mode**.
   This is the trust foundation; don't defer it — you're emailing real VCs and corporates.
4. **`outreach-funnel`** — activity-event backbone + drafted→sent→replied→scheduled state machine.
5. **`meeting-scheduler`** — deterministic mutual-availability + booking; the LLM only drafts the
   message.
6. **`quality-loop-and-eval`** — score match slates and drafts before scaling volume.
7. **`security-and-pii`** + **`cost-controls`** — woven through **all** of the above, not bolted on.

## Running the deterministic scripts

Every script is stdlib-only (Python 3.11+), importable, and runnable as a CLI. Tests use `pytest`:

```bash
cd <skill>/scripts && python -m pytest -q      # or: uv run --with pytest python -m pytest -q
```

Full suite as of authoring: **175 tests, all passing**
(matching-engine 28 · grounding 6 · entity-data-model 40 · outreach-funnel 15 ·
meeting-scheduler 27 · quality-loop 21 · security-and-pii 15 · cost-controls 23).

`_SPEC.md` records the shared authoring conventions used to build the set.

## The one lesson above all others

**Never invent an entity.** Every match, every sentence of outreach, every figure must trace to a
real partner row or the startup's own intake. For a matchmaker whose output lands in a real
investor's inbox under a government sponsor's name, that discipline is the whole product. It lives
in `grounding-and-verification`; copy it first.
