---
name: entity-data-model
description: >-
  Data-model foundation for the Deal-flow Matchmaker — how to shape the
  matchable-entity tables (one typed `partners` table + `startups` intake), the
  closed canonical sector/capability taxonomy, PII separation, and the optional
  RAG layer. Use this the moment you design or change any schema: adding a
  partner type or column, defining sector/capability/stage tags, writing an
  intake form, deciding where contact data lives, or setting up semantic search.
  Trigger on "partners table", "startup intake", "sector tags", "taxonomy",
  "canonical slugs", "what fields do we store", "entity schema", or "embedding
  table". Get this right on day one — retrofitting it was a large painful
  migration in the reference codebase.
allowed-tools: Bash, read, write, edit
---

# Entity data model (Deal-flow Matchmaker)

The shape of the data is what makes or breaks the matcher, the grounding
discipline, and the outreach funnel — they all read these tables. This skill
defines the entity shapes and the taxonomy that keeps matching from silently
returning nothing. Provenance: patterns §3 (all of 3.1–3.3), §1.2 (tag drift),
§9 pains #1/#8/#10, §10 step 1 of `.claude/patterns/market-entry-secrets.md`.

Concrete field-by-field shapes and the investor schema live in
[`references/entity-shapes.md`](references/entity-shapes.md) — read it when you
actually write columns. This file is the reasoning and the workflow.

## When to use this

Reach for this before any of:

- designing or altering `partners`, `startups`, taxonomy, or a RAG/embedding table;
- adding a `partner_type` or a type-specific column;
- deciding the sector / capability / stage / research-domain vocabulary;
- writing or extending the startup intake form;
- deciding where a piece of contact/PII data should live;
- choosing tags to match on ("should this be `sector_tags` or a label?").

If you're building the *matcher* over these tables, that's the matching-engine
skill; if you're *generating outreach* from them, that's the grounding skill.
This skill owns the shapes they depend on.

## Core principles (the why)

**One matching contract across every entity.** Every matchable row carries the
same core: `sector_tags[]` (the common axis), a domain array, a
`sector_agnostic` wildcard flag, `slug`/`location`/`is_active`. One query shape
then works across all partner types — the matcher, the freshness job, and the
RAG indexer never branch per type. Diverge the contract and every consumer grows
a special case.

**The taxonomy is a CLOSED set, built on day one.** Entity tags and intake tags
must all be members of a canonical slug list. This is the single most important
decision here: array-overlap matching **silently matches nothing** on any
tag/label mismatch, and a canonical tag that exists in zero rows is a filter
option or match category that always comes back empty. The reference codebase
hit this repeatedly (pain #1) and paid for retrofitting a canonical layer over
live data as a large migration (pain #10). Close the vocabulary first; validate
it in CI.

**Match on stable slugs, never on display labels.** Store `"fintech"` in
`sector_tags`; render "Financial Technology" in the UI from the taxonomy's
`label`. Matching off a human-readable string is how drift creeps in — the label
changes, the array doesn't, matches vanish silently.

**Every intake field must be wired to matching or generation — or you don't
collect it.** Asking a startup for `target_market` and then never referencing it
in a match rule or a prompt is wasted effort and a false promise (pain #8, three
dead fields in the reference codebase). Keep an explicit `wired_fields` list and
test that no field escapes it.

**PII is separate and access-gated, always.** Contact data never sits in the
matchable row: matching doesn't need it, LLM context must never see it, and it
carries erasure/consent duties the matchable columns don't. Real contact data
never enters the repo — synthetic fixtures only (the reference repo leaked
hundreds of real people's PII into public git history).

## Workflow: standing up the data model

1. **Draft the canonical taxonomy first.** One slug list each for sectors,
   capabilities, and the stage ladder, each row `{slug, label, keywords[]}`.
   `keywords[]` is the alias map that normalises free-text/scraped input **into**
   a slug before write — not a second vocabulary. Keep the slug set closed.

2. **Model one `partners` table with a `partner_type` enum**
   (`corporation | university | research_institution | investor`): the universal
   contract (§1 of the reference) + a type-specific block, null for the types
   that don't use it. Investors get the richest shape — `stage_focus[]`,
   `check_size_min/max` + currency, `leads_deals`, `currently_investing`,
   `portfolio_companies[]`; universities get `research_domains[]`; corporates get
   `open_challenges[]`. One table keeps every subsystem uniform.

3. **Put PII in a separate `partner_contacts` table** with a `consent_status`
   and expose matchable data through a PII-safe view that lists columns
   explicitly (never `SELECT *`).

4. **Design the `startups` intake as a wired contract.** For every field, name
   the match rule or prompt that consumes it. If you can't, cut the field. Record
   the consumed field names as the `wired_fields` list the validator checks.

5. **Add the RAG layer only if array-overlap recall proves too thin.** A derived,
   rebuildable index with `content` (PII-stripped), `embedding`,
   `content_hash`/`embedded_hash` staleness, and one access-scoped read RPC whose
   hybrid score is `0.6·cosine + 0.25·keyword + 0.15·fuzzy-title`.

6. **Wire `taxonomy_validator.py` into CI** so drift, junk tags, and dead fields
   fail the build instead of shipping empty match slates.

## Deterministic helpers (scripts/)

### `scripts/taxonomy_validator.py`

Validates a taxonomy + entity tags against a **closed** canonical slug list. The
LLM proposes tags and fields; this script decides — deterministically — whether
they're legal. Importable functions (`normalise`, `is_junk`, `find_dead_fields`,
`find_duplicate_canonical`, `validate`, ...) plus a JSON-reading CLI.

Input JSON:

```json
{
  "canonical_slugs": ["fintech", "healthtech", "ai"],
  "entities": [{ "id": "partner-1", "tags": ["fintech", "ai"] }],
  "intake_fields": ["sector", "stage", "target_market"],
  "wired_fields": ["sector", "stage"]
}
```

What it flags:

- **tag drift** — an entity tag not in the canonical set (pain #1);
- **junk tags** — `unknown` / `n/a` / `-` / empty on an entity or in the
  canonical list;
- **duplicate canonical slugs** — two spellings splitting matches;
- **dead intake fields** — declared but not in `wired_fields` (pain #8);
- **unused canonical slugs** — a canonical tag matched by zero entities (a dead
  tag); a warning by default, an error under `--strict`.

Run it:

```bash
python taxonomy_validator.py taxonomy.json          # text summary, exit 1 on error
python taxonomy_validator.py taxonomy.json --json    # full machine-readable report
python taxonomy_validator.py - --strict < taxonomy.json   # stdin; unused slugs fail too
```

Use it in CI on the real taxonomy + a dump of live entity tags + your declared
intake/wired field lists. Run it whenever you add a tag, a partner type, or an
intake field.

Tests: `cd scripts && python -m pytest -q` (40 tests).

## Pitfalls this prevents

- **#1 Tag/label vocabulary drift → silent empty matches.** Closed canonical
  slug list, ID/slug-based tags, and a validator that fails on drift + dead
  tags (`unused_canonical`).
- **#8 Dead intake fields.** The `wired_fields` contract + `find_dead_fields`
  fail the build when a collected field influences nothing.
- **#10 Migration/taxonomy discipline.** Building the canonical layer on day one
  avoids the large retrofit migration; keeping the slug set closed and tested
  avoids the tag divergence that forced it.
- **PII in git / broad public views** (§6.3 of the pattern doc). Contact data in
  a separate access-gated table, matchable data behind an explicit-column
  public view, synthetic fixtures only.

## References

- [`references/entity-shapes.md`](references/entity-shapes.md) — field-by-field
  shapes: universal contract, the typed `partners` table, the full investor
  schema, PII table, the wired `startups` intake, canonical taxonomy tables, and
  the RAG layer.
- `.claude/patterns/market-entry-secrets.md` — §3 (data model), §1.2 (the
  array-overlap gotcha), §9 pains #1/#8/#10, §10 step 1.
