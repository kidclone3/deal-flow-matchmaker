---
name: profile-extraction
description: Extract structured startup, VC, or angel investor profiles from unstructured documents (pitch decks, websites, PDFs, text). Use when the user has a pitch deck, a company website URL, or raw startup text and needs structured JSON fields for a matching database or deal-flow pipeline.
allowed-tools: Bash, fetch_content, document_parse, write, read, edit
---

# Profile Extraction

Turn unstructured startup descriptions, pitch decks, and websites into structured, database-ready profiles. Uses LLM extraction with bilingual support (Vietnamese + English) and outputs the same provenance schema as `entity-enrichment`.

## When to use

- A startup submits a pitch deck and you need structured profile fields
- You scrape a startup's website and want to normalize the content
- You have free-text descriptions from NIC's internal database or forms
- You need to extract fields from a VC's strategy page or fund factsheet
- Any unstructured text → structured JSON for the matching pipeline

## How it works

Three extraction paths, depending on what input you have:

| Input type | Tool | Extraction method |
|-----------|------|-------------------|
| **Pitch deck (PDF)** | `document_parse` → text → LLM prompt | Full-structure extraction (28 fields) |
| **Company website (URL)** | `fetch_content` → markdown → LLM prompt | Product/company-focused extraction |
| **Raw text (form, description)** | Direct → LLM prompt | Targeted extraction from whatever text exists |

## Extraction prompts

### Path A: Full startup profile (from pitch deck text)

```
You are an analyst extracting structured information from a startup pitch deck. 
Return ONLY valid JSON with the fields below. Use null for missing fields. 
Do not invent or guess — if a field is not mentioned in the text, use null.

Extract the following from this startup pitch deck text:

COMPANY:
- name: company legal name
- founded: founding year (integer)
- country: headquarters country
- website: company website URL
- industry: array of industry sectors (e.g., ["agritech", "ai", "iot"])
- description_vi: 2-3 sentence Vietnamese summary of what the company does
- description_en: 2-3 sentence English summary of what the company does

FOUNDER:
- founder_name: lead founder full name
- founder_background: brief professional background (1-2 sentences)
- founder_education: array of educational institutions
- founder_linkedin: LinkedIn URL if present
- previous_exits: array of prior company exits (null if none)

PRODUCT:
- business_model: one of ["B2B", "B2C", "B2B2C", "B2G", "marketplace", "platform"]
- target_customer: who they sell to (1 sentence)
- usp: unique selling proposition (1-2 sentences)
- technology_stack: array of key technologies used
- competitors: array of named competitors

TRACTION (use null for all if not disclosed):
- users: total users or null
- customers: paying customers or null
- revenue_model: how they make money (1 sentence)
- key_metrics: any metrics mentioned (users, revenue, growth rate — 1 sentence)
- notable_customers: array of named customers/partners

FUNDRAISING:
- funding_raised_total: total funding raised to date (e.g., "$1.2M")
- last_round: round name (e.g., "Seed", "Series A")
- last_round_amount: amount of last round
- valuation: valuation if disclosed
- existing_investors: array of named investors
- currently_raising: boolean — are they actively fundraising?
- amount_seeking: amount they are currently raising (null if not disclosed)
- use_of_funds: what they will use new funds for (1 sentence)

LOOKING FOR:
- looking_for: array from ["funding", "corporate_pilot", "rd_collaboration", "talent", "market_access", "mentorship", "strategic_partnership"]

Pitch deck text:
{pitch_deck_text}

JSON:
```

### Path B: Company + founder profile (from website content)

```
You are an analyst extracting structured information from a startup's website.
Return ONLY valid JSON. Use null for missing fields. Do not invent data.

From the following website content, extract:

COMPANY:
- name: company name
- description_en: 2-sentence English summary
- description_vi: 2-sentence summary in Vietnamese (if the site has Vietnamese content; otherwise null)
- industry: array of sectors
- business_model: inferred from text (B2B, B2C, B2B2C, B2G, marketplace, platform)
- target_customer: who they serve (1 sentence)

PRODUCT:
- product_name: main product name
- product_description: 1-2 sentences on what the product does
- usp: key differentiators mentioned
- technology_keywords: array of tech terms found (AI, blockchain, IoT, etc.)

TEAM:
- founder_names: array of founder names found
- team_size_mentioned: any team size mentioned (integer or null)
- key_team_members: array of {name: "...", role: "..."}

SOCIAL PRESENCE:
- linkedin: LinkedIn URL
- facebook: Facebook URL
- contact_email: public contact email

TRACTION (if mentioned):
- metrics_mentioned: any numbers (users, revenue, growth) — free text
- notable_customers: array of named customers
- awards: array of awards or recognitions

Website content:
{website_content}

JSON:
```

### Path C: VC fund / angel profile (from website or text)

```
You are an analyst extracting structured information about an investor.
Return ONLY valid JSON. Use null for missing fields.

For ANGEL INVESTORS, do NOT extract: DOB, age, ID numbers, passport, tax ID, 
personal phone, home address, KYC status.

From the following text, extract:

IDENTITY:
- name: full name
- type: "vc" or "angel"
- location: city, country
- linkedin: LinkedIn URL
- website: personal or fund website

INVESTMENT PROFILE (for VCs):
- fund_name: legal fund name
- aum: assets under management if disclosed
- stage_focus: array of stages (e.g., ["pre_seed", "seed", "series_a"])
- check_size_range: typical investment range (e.g., "$500K-$2M")
- sector_focus: array of sectors
- geography_focus: array of target geographies
- fund_size: total fund size if disclosed (as separate from AUM)

INVESTMENT PROFILE (for angels):
- ticket_size: typical check size
- stage_preference: array of stages
- sector_interest: array of sectors
- geography_preference: array of locations

PORTFOLIO:
- portfolio_companies: array of {name: "...", sector: "...", stage: "..."}
- notable_exits: array of company names
- vietnam_investments: any Vietnam-based portfolio companies (array)

Text to analyze:
{text}

JSON:
```

---

## How to run the extraction

### For a pitch deck (PDF)

```
1. document_parse(path="path/to/pitchdeck.pdf", format="text")
2. Take the returned text
3. Use the Path A prompt above with {pitch_deck_text} filled in
4. Parse the JSON response
5. Add provenance wrapper: source_url = path to deck, source_type = "pitch_deck", confidence = "high" for directly mentioned fields
```

### For a company website

```
1. fetch_content(url="https://startup.com", urls=["https://startup.com/about", "https://startup.com/team"])
2. Concatenate the markdown from all pages
3. Use the Path B prompt with {website_content}
4. Parse JSON
5. Add provenance wrapper per field
```

### For raw text (form submission, NIC database)

```
1. Use whichever path prompt best matches the text
2. Parse JSON
3. Set source_type = "self_reported" and confidence = "medium"
```

---

## Output format (agent→spine contract, R3)

In the spine's onboarding saga, `extract` runs **after** `enrich` and **normalizes** the
enriched data into the compact matching fields the rule-filter and matcher consume.

**Do NOT write files.** Emit your **terminal message as a single fenced ` ```json ` block**
conforming to `schemas/extract.json`, with exactly these keys:

```json
{
  "sectors": ["ai", "agritech"],
  "looking_for": ["funding", "corporate_pilot"],
  "stage": "seed",
  "description_en": "...",
  "description_vi": "..."
}
```

- `sectors` — **canonical English** tags (see Bilingual handling below): normalize
  `enterprise_ai`/`ai_agents`/`automation` → `ai`; `clean_energy` → `cleantech`;
  `nông nghiệp`/`agritech` → `agritech`; `healthcare`/`biotech` → `healthtech`;
  `logistics`/`supply_chain` → `supply_chain`; keep `fintech`, `robotics`,
  `semiconductor`, `iot`, `deep_tech`.
- `looking_for` — from `["funding","corporate_pilot","rd_collaboration","talent","market_access","strategic_partnership"]`; default `["funding"]` for a startup when unknown.
- `stage` — funding stage string or `null`. `description_en`/`description_vi` — 1-2 sentences or `null`.

Derive only from the provided data — do not invent facts. `write` is scratch-only.

**When producing the richer per-type profile** (pitch-deck / website paths above), every
field still wraps `{value, source_url, source_type, confidence}`:

**Confidence rules for extraction:**
- `high` — directly stated in the source text (exact number or name)
- `medium` — inferred from context by LLM (e.g., industry from product description)
- `low` — the LLM guessed based on limited signals

## Merge strategy with entity-enrichment

When both `entity-enrichment` (web scraping) and `profile-extraction` (document parsing) produce overlapping fields:

1. **Prefer directly stated over inferred** — if the pitch deck says "founded 2023" (high from extraction) and Crunchbase says "founded 2023" (high from enrichment), merge with both sources
2. **Prefer extraction over scraping for product/team** — the startup's own deck is more authoritative than third-party data
3. **Prefer enrichment over extraction for funding** — Crunchbase has more comprehensive round data than most pitch decks
4. **When sources conflict** — record both values with their sources and flag for human review

## Bilingual handling

NIC startups often have mixed Vietnamese/English content. When extracting:

1. If the content is Vietnamese, fill `description_vi` from the text and ask the LLM to produce `description_en` as a translation
2. If the content is English, fill `description_en` from the text and produce `description_vi` as a translation
3. Always preserve the original language for quoted fields (product descriptions, USP)
4. Normalize sector tags to English (e.g., "nông nghiệp" → "agritech") for matching compatibility
