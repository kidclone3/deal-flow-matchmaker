# Entity shapes — field-by-field reference

Concrete column shapes for the Deal-flow Matchmaker data model. Provenance:
distilled from the Market Entry Secrets Postgres schema (`partners` generalises
MES's per-directory tables; the investor shape is lifted from MES's
`investors`). Described as **shapes**, not a specific SQL dialect — `text[]`
means "an array/list of short slugs", `enum` means "a closed set of string
values", timestamps and booleans are whatever your datastore calls them.

## Table of contents

1. [The universal matchable-entity contract](#1-the-universal-matchable-entity-contract)
2. [The `partners` table (typed via `partner_type`)](#2-the-partners-table-typed-via-partner_type)
3. [Type-specific columns](#3-type-specific-columns)
   - 3a. [Investor (the richest shape — steal this)](#3a-investor-the-richest-shape--steal-this)
   - 3b. [University / research institution](#3b-university--research-institution)
   - 3c. [Corporation](#3c-corporation)
4. [PII: kept separate and access-gated](#4-pii-kept-separate-and-access-gated)
5. [The `startups` intake shape (every field wired)](#5-the-startups-intake-shape-every-field-wired)
6. [The canonical taxonomy tables](#6-the-canonical-taxonomy-tables)
7. [The optional RAG layer](#7-the-optional-rag-layer)

---

## 1. The universal matchable-entity contract

Every matchable entity — whatever its type — carries the same matching contract
so one query shape works across all of them:

| Field | Shape | Purpose |
|-------|-------|---------|
| `id` | uuid / stable key | primary key |
| `name` | text | display |
| `slug` | text, unique | canonical URL / stable external reference |
| `sector_tags` | `text[]` | **the common cross-entity axis** — canonical sector slugs |
| `capability_tags` | `text[]` | what the entity offers/seeks (canonical capability slugs) |
| `sector_agnostic` | boolean, default false | wildcard opt-in: matches any sector |
| `location` | text | human-readable ("Sydney, AU") — fuzzy match only |
| `location_id` | fk → `locations` | structured location for exact geo gates |
| `is_active` | boolean, default true | soft lifecycle — never hard-delete matchable rows |
| `data_health_score` | int 0–100, nullable | freshness/completeness; feeds the scorer's freshness delta |
| `created_at` / `updated_at` | timestamp | audit + staleness |

Rules that make the contract hold:

- **Tags are canonical slugs, never display labels.** Match off `sector_tags`
  containing `"fintech"`, never off a rendered "Financial Technology" string.
  Label↔tag drift is the #1 silent-empty-match bug (pain #1).
- **`sector_agnostic` is an explicit opt-in**, scored with a smaller bonus than
  a genuine sector hit — a generalist shouldn't outrank a specialist.
- **PII is NOT in this contract.** Contact columns live in a separate,
  access-gated place (§4).

## 2. The `partners` table (typed via `partner_type`)

One table, one `partner_type` enum, shared matching columns from §1 plus a JSON
or per-type-nullable block of type-specific columns. One table (not four) keeps
the matcher, the RAG indexer, and the funnel uniform — they operate on
"a partner" without branching per type.

```
partners
  ... all universal columns from §1 ...
  partner_type   enum('corporation','university','research_institution','investor')
  description    text          -- PII-stripped narrative, safe for LLM context
  website        text
  partnership_types text[]     -- how they want to engage: pilot, licensing, co-dev, invest, ...
  -- type-specific columns follow (§3); null for the types that don't use them
```

Why an enum, not four tables: the matching query, the freshness cron, the RAG
index, and the outreach funnel all treat rows uniformly and filter by
`partner_type` only when the domain genuinely differs. Adding a fifth type later
is an enum value + a few nullable columns, not a new table wired into every
subsystem.

## 3. Type-specific columns

Null for partner types that don't use them. Validate at write time that a row's
populated type-specific columns match its `partner_type`.

### 3a. Investor (the richest shape — steal this)

Directly modelled on MES's `investors`. This is the most matching-relevant
partner type, so it carries the most structured matching signal:

| Field | Shape | Matching role |
|-------|-------|---------------|
| `stage_focus` | `text[]` | canonical stage slugs: `pre-seed`, `seed`, `series-a`, ... — gate a seed startup out of a growth-only fund |
| `check_size_min` | numeric (minor units) | lower bound of typical cheque |
| `check_size_max` | numeric (minor units) | upper bound — a startup's raise must intersect `[min, max]` |
| `check_size_currency` | text (ISO 4217) | so amounts are comparable, not naively numeric |
| `leads_deals` | boolean | does this fund lead rounds? (a startup needing a lead filters on it) |
| `currently_investing` | boolean | **hard gate** — a closed/dormant fund should never be surfaced |
| `portfolio_companies` | `text[]` | grounding fuel: real portfolio names the outreach draft may cite (never invent one) |
| `sector_focus` | `text[]` | thesis sectors (may differ from generic `sector_tags`) |
| `geo_mandate` | `text[]` | regions the fund invests in — feeds the `geo_out_of_mandate` exclusion |

Money is stored in **minor units + explicit currency**, never a float, so
`check_size` intersection is exact and cross-currency comparisons are deliberate.

### 3b. University / research institution

| Field | Shape | Matching role |
|-------|-------|---------------|
| `research_domains` | `text[]` | canonical research-domain slugs — match a deep-tech startup to a lab |
| `tech_transfer_office` | boolean | can they license IP / spin out? |
| `collaboration_modes` | `text[]` | `sponsored-research`, `licensing`, `phd-secondment`, ... |

### 3c. Corporation

| Field | Shape | Matching role |
|-------|-------|---------------|
| `open_challenges` | `text[]` | canonical challenge/need slugs the corp is actively sourcing for — the primary match signal for corporates |
| `procurement_ready` | boolean | can they actually buy/pilot, or is it scouting only? |
| `business_units` | `text[]` | which division the outreach should target |

## 4. PII: kept separate and access-gated

Contact and personally-identifying data is **never** in the matchable row.
Reasons: matching never needs it, LLM context must never see it, and it carries
erasure/consent obligations the matchable columns don't.

```
partner_contacts                     -- access-gated, service-role writes only
  partner_id     fk → partners
  contact_email  text                -- WITH CHECK: looks like an email
  contact_name   text
  linkedin_url   text
  phone          text
  consent_status enum('pending','granted','withdrawn')   -- erasure/consent path
  created_at / updated_at
```

- Expose directory data through a **PII-safe public view** that selects only the
  matchable columns — never `SELECT *`. (MES leaked email through a public view
  with a too-broad predicate; get the view's row filter right.)
- **Never commit real contact data** — no CSVs, no seed SQL, no fixtures. Load
  real contacts at runtime via a privileged path. Synthetic data only in the
  repo (pain: hundreds of real people's PII ended up in MES's public git
  history).
- Plan an **erasure/export path from day one**: `consent_status='withdrawn'`
  must remove the person from every surface, including any RAG index.

## 5. The `startups` intake shape (every field wired)

The intake is the startup's side of the match. The governing rule: **every
field you collect must be referenced by a matching rule or a generation prompt,
or you don't collect it** (pain #8 — MES collected `target_market`,
`revenue_stage`, `target_customer_description` and never used them). The
`wired_fields` list in `taxonomy_validator.py` is exactly this contract, tested.

| Field | Shape | Wired into |
|-------|-------|-----------|
| `id` / `slug` | key | — |
| `name` | text | outreach draft (grounding) |
| `sector_tags` | `text[]` | matching (`ov` against partner `sector_tags`) |
| `capability_needs` | `text[]` | matching (what they seek ↔ partner `capability_tags` / `open_challenges`) |
| `stage` | enum/slug | matching (↔ investor `stage_focus`); exclusion gate |
| `raise_target_min/max` | numeric + currency | matching (intersect investor `check_size`) |
| `location` / `location_id` | text / fk | geo gate |
| `one_liner` | text | outreach draft (grounding) |
| `traction_facts` | `text[]` / jsonb | outreach draft (grounding — real, citable facts only) |
| `partnership_goals` | `text[]` | matching (which `partner_type`s to target) |

If a candidate field can't name a column in "wired into", cut it. Add a test (or
run `taxonomy_validator.py` with `intake_fields` + `wired_fields`) that fails
when an unwired field appears.

## 6. The canonical taxonomy tables

Build these **on day one** — retrofitting a canonical layer over live tagged
rows was a large, painful migration in MES (their MES-110).

```
sector_taxonomy
  slug        text primary key      -- the canonical form, e.g. 'fintech'
  label       text                  -- display, e.g. 'Financial Technology'
  keywords    text[]                -- synonyms/aliases that map INTO this slug
  is_active   boolean

capability_taxonomy   -- same shape, for capability/challenge/research-domain slugs
stage_taxonomy        -- same shape, for the closed stage ladder
```

- The set of `slug`s is **closed**: entity tags and intake tags must all be
  members. `taxonomy_validator.py` enforces this.
- `keywords[]` is how free-text or scraped input is normalised **into** a
  canonical slug before it's written — the alias map, not a second vocabulary.
- Every canonical slug should match ≥1 entity row; a slug matching zero rows is
  a dead tag (the validator's `unused_canonical` warning). Dead tags mean a
  filter option or a match category that always returns empty.

## 7. The optional RAG layer

Only if array-overlap recall proves insufficient and you add semantic matching.

```
match_index                         -- derived, rebuildable; NOT source of truth
  source_table   text               -- e.g. 'partners'
  source_id      fk
  entity_type    text
  title          text
  content        text               -- PII-STRIPPED narrative for embedding
  embedding      vector(1536)        -- or your index's dimension
  content_hash   text               -- hash of `content` when last written
  embedded_hash  text               -- hash of `content` when last embedded
  visibility     text               -- access scope, enforced in the read RPC
  updated_at     timestamp
```

- **Staleness = `embedding IS NULL OR embedded_hash <> content_hash`.** A
  refresh job (capped batch, e.g. 100 rows/run) re-embeds only stale rows.
- **PII-strip `content` before it's written** — the embedded text can surface in
  LLM context and search results.
- **One access-scoped read path**, a single `SECURITY DEFINER`-style RPC that
  enforces `visibility` **inside** the function (never trusts the caller's
  claimed scope). Its hybrid score, a good starting weighting:

  ```
  score = 0.6 * cosine_similarity
        + 0.25 * keyword_rank        (full-text over content)
        + 0.15 * fuzzy_title_match   (trigram over title)
  ```

  Hybrid (vector + keyword + fuzzy-title) beats pure vector for entity matching:
  vector finds "similar", keyword anchors exact terms, fuzzy-title rescues
  near-miss names. The vector index widens **recall**; the deterministic scorer
  (elsewhere) still governs final **order**.
