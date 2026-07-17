---
name: dealflow-match
description: Match startups with investors, corporations, universities, and research institutions using a 3-stage hybrid pipeline: rule-based filtering → SBERT semantic scoring → LLM explanation. Use when you have enriched startup profiles and a partner database and need ranked, explained matches with personalized outreach drafts.
allowed-tools: Bash, write, read, edit, web_search, fetch_content
---

# Deal-flow Match

Run the 3-stage matching engine that powers the deal-flow matchmaker. Takes structured startup profiles (from `entity-enrichment` or `profile-extraction`) and a partner database, outputs ranked matches with rationale and personalized email drafts.

## When to use

- A startup has been onboarded and needs partner recommendations
- Batch-matching all startups in the database against all partners
- A NIC staff member wants to see "why this match?" explanations
- Generating personalized outreach emails for top matches
- Re-scoring matches after a startup or partner profile is updated

## Architecture

```
┌───────────────────────────────────────────────────┐
│                  Match Pipeline                     │
│                                                    │
│  Startup Profile ──► Stage 1: Rule Filter          │
│                            │                       │
│              Partner DB ───┘                       │
│                            │                       │
│                     ~50 candidates                 │
│                            │                       │
│                     Stage 2: SBERT Score           │
│                            │                       │
│                     Ranked by similarity           │
│                            │                       │
│                     Stage 3: LLM Explain           │
│                      (top 5 matches only)           │
│                            │                       │
│              ┌─────────────┼─────────────┐         │
│              ▼             ▼             ▼         │
│         Match cards   Rationales   Email drafts    │
└───────────────────────────────────────────────────┘
```

---

## Stage 1: Rule-Based Filtering

### Logic

Filter partners by hard constraints. A partner must pass ALL applicable rules to proceed to Stage 2.

**For investor partners:**

| Rule | Condition | Action if fail |
|------|-----------|---------------|
| Sector overlap | `startup.sectors ∩ partner.sectors ≠ ∅` | REMOVE |
| Stage match | `startup.stage ∈ partner.investment_stage` | REMOVE |
| Geography match | `startup.location ⊆ partner.geography` (fuzzy) | REMOVE |
| Purpose match | If startup wants "funding", partner must be "investor" type | REMOVE if mismatch |

**For corporate partners:**

| Rule | Condition | Action if fail |
|------|-----------|---------------|
| Sector overlap | `startup.sectors ∩ partner.innovation_areas ≠ ∅` | REMOVE |
| Purpose match | One of startup's `looking_for` must match `["corporate_pilot", "strategic_partnership"]` | REMOVE |

**For university/research partners:**

| Rule | Condition | Action if fail |
|------|-----------|---------------|
| Domain overlap | `startup.technology_stack ∩ partner.research_domains ≠ ∅` | REMOVE |
| Purpose match | `"rd_collaboration" ∈ startup.looking_for` | REMOVE |

### Implementation (Python)

```python
def stage_1_filter(startup: dict, partners: list[dict]) -> list[dict]:
    filtered = []
    
    for partner in partners:
        # --- Sector overlap (required for all partner types) ---
        startup_sectors = set(startup.get("sectors", []) or [])
        partner_sectors = set(partner.get("sectors", []) or [])
        
        # Also check innovation_areas / research_domains for non-investors
        if partner["type"] in ("corporation",):
            partner_sectors |= set(partner.get("innovation_areas", []) or [])
        if partner["type"] in ("university", "research_institution"):
            partner_sectors |= set(partner.get("research_domains", []) or [])
        
        if not (startup_sectors & partner_sectors):
            continue  # No sector overlap — skip
        
        # --- Investor-specific: stage alignment ---
        if partner["type"] == "investor":
            investor_stages = set(partner.get("investment_stage", []) or [])
            startup_stage = startup.get("stage")
            if startup_stage and investor_stages and startup_stage not in investor_stages:
                continue
        
        # --- Purpose alignment ---
        looking_for = set(startup.get("looking_for", []) or [])
        
        if partner["type"] == "investor":
            if "funding" not in looking_for:
                continue
        
        if partner["type"] == "corporation":
            if not (looking_for & {"corporate_pilot", "strategic_partnership", "market_access"}):
                continue
        
        if partner["type"] in ("university", "research_institution"):
            if not (looking_for & {"rd_collaboration", "talent"}):
                continue
        
        filtered.append(partner)
    
    return filtered
```

### What to do when data is sparse

Many NIC startups and partners will have incomplete sector/stage data. Fallback rules:

1. **Missing sectors:** Use LLM to infer sectors from `description_en` / `description_vi` at match time
2. **Missing stage:** Skip stage check (don't filter out for this reason) — flag as `low_confidence_filter`
3. **Missing geography:** Assume "Vietnam-wide" as default for Vietnamese entities

---

## Stage 2: SBERT Semantic Scoring

### Setup (one-time)

```bash
pip install sentence-transformers scikit-learn numpy
```

### Implementation (Python)

```python
from sentence_transformers import SentenceTransformer
from sklearn.metrics.pairwise import cosine_similarity
import numpy as np
import json
import os

# Use Vietnamese-optimized model for NIC's ecosystem
MODEL_NAME = "keepitreal/vietnamese-sbert"
# Fallback if Vietnamese model unavailable
FALLBACK_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

class SemanticScorer:
    def __init__(self, model_name=MODEL_NAME):
        try:
            self.model = SentenceTransformer(model_name)
        except Exception:
            print(f"Warning: {model_name} not available, falling back to {FALLBACK_MODEL}")
            self.model = SentenceTransformer(FALLBACK_MODEL)
    
    def _make_text(self, entity: dict) -> str:
        """Build a composite text representation from all available fields."""
        parts = []
        for field in ["description_en", "description_vi", "name"]:
            val = entity.get(field)
            if val:
                parts.append(str(val))
        # Add sector keywords explicitly for better matching
        sectors = entity.get("sectors", []) or []
        if sectors:
            parts.append(" ".join(sectors))
        # For investors, add thesis
        thesis = entity.get("investment_thesis", "")
        if thesis:
            parts.append(str(thesis))
        return " ".join(parts)
    
    def score(self, startup: dict, partners: list[dict]) -> list[dict]:
        """Score all partners against one startup."""
        startup_text = self._make_text(startup)
        partner_texts = [self._make_text(p) for p in partners]
        
        # Encode all at once for efficiency
        startup_emb = self.model.encode([startup_text])[0]
        partner_embs = self.model.encode(partner_texts)
        
        results = []
        for i, partner in enumerate(partners):
            # Semantic similarity (0-1)
            semantic_score = float(
                cosine_similarity([startup_emb], [partner_embs[i]])[0][0]
            )
            
            # Sector overlap bonus (0-1)
            startup_sectors = set(startup.get("sectors", []) or [])
            partner_sectors = set(partner.get("sectors", []) or [])
            if startup_sectors:
                sector_score = len(startup_sectors & partner_sectors) / len(startup_sectors)
            else:
                sector_score = 0.5  # Neutral if no sector data
            
            # Composite: weighted average
            composite = 0.6 * semantic_score + 0.4 * sector_score
            
            results.append({
                "partner_id": partner.get("id"),
                "partner_name": partner.get("name"),
                "partner_type": partner.get("type"),
                "semantic_score": round(semantic_score, 4),
                "sector_overlap_score": round(sector_score, 4),
                "composite_score": round(composite * 100, 1),
            })
        
        # Sort by composite score descending
        results.sort(key=lambda x: x["composite_score"], reverse=True)
        return results
```

### Expected performance

| # Partners | Encode time (first run) | Score time | Total |
|-----------|------------------------|------------|-------|
| 50 | ~2s (download model) | <100ms | ~2s |
| 500 | ~2s | ~500ms | ~2.5s |
| 5,000 | ~2s | ~5s | ~7s |

Pre-compute and cache embeddings for all partners in the database. On match, only encode the new startup.

---

## Stage 3: LLM Explanation

Only run on the top 5 matches (to control cost and latency).

### Prompt

```
You are a match analyst at Vietnam National Innovation Center (NIC).

Explain why this startup and partner are a strong match. Be specific, reference 
actual alignment points, and write in a professional but engaging tone.

STARTUP
- Name: {startup_name}
- Sector: {startup_sectors}
- Stage: {startup_stage}
- Description: {startup_description}
- Looking for: {startup_looking_for}

PARTNER
- Name: {partner_name}
- Type: {partner_type}
- Sector/Interest: {partner_sectors}
- Description: {partner_description}
- {investor_context}

MATCH SCORES
- Composite match: {composite_score}/100
- Semantic similarity: {semantic_score}
- Sector overlap: {sector_overlap}

Write 2-3 sentences explaining:
1. What specifically aligns between them
2. What concrete value this partnership could create
3. One potential risk or concern (to show balanced analysis)

Be concise. Keep it under 80 words.

Explanation:
```

Where `{investor_context}` varies by partner type:

**Investor:** `Investment stage: {stage}. Check size: {check_size}.`  
**Corporation:** `Innovation areas: {innovation_areas}.`  
**University:** `Research domains: {research_domains}.`

---

## Output format

Write results to `outputs/matches/{startup_slug}_matches.json`:

```json
{
  "startup": {
    "id": "startup_001",
    "name": "EcoFarm AI",
    "matched_at": "2026-07-18T..."
  },
  "pipeline_stats": {
    "partners_total": 200,
    "stage_1_passed": 47,
    "stage_2_scored": 47,
    "stage_3_explained": 5,
    "match_time_ms": 2340
  },
  "matches": [
    {
      "rank": 1,
      "partner_id": "investor_003",
      "partner_name": "Mekong Capital",
      "partner_type": "investor",
      "scores": {
        "composite": 87.3,
        "semantic": 0.8421,
        "sector_overlap": 0.92
      },
      "rationale": "Mekong Capital's focus on agritech across Vietnam directly aligns with EcoFarm AI's AI-driven supply chain platform. ...",
      "rationale_vi": "Mekong Capital tập trung vào agritech tại Việt Nam phù hợp trực tiếp với nền tảng chuỗi cung ứng AI của EcoFarm AI. ...",
      "email_draft": null,
      "email_draft_vi": null
    }
  ]
}
```

---

## Email generation (optional Stage 4)

For matches where the NIC user wants to send outreach:

```
You are an outreach coordinator at Vietnam National Innovation Center (NIC).

Write a personalized email introducing {startup_name} to {partner_name}.

CONTEXT
- Startup: {startup_name} — {startup_description_en}
- Partner: {partner_name} — {partner_type}. {partner_description_en}
- Match rationale: {match_rationale}
- NIC staff: {nic_staff_name}

REQUIREMENTS
- Language: {"Vietnamese" if partner_is_vietnam_based else "English"}
- Tone: Professional, warm, specific to the match
- Length: Under 150 words
- Include: Why NIC is making this intro, why the match makes sense, a clear next step
- Do NOT invent: meeting times, past interactions, or any facts not provided above

Email:
```

---

## Batch matching mode

When running matches for multiple startups:

```python
def batch_match(startups: list, partners: list, llm_client=None):
    scorer = SemanticScorer()
    all_results = []
    
    for startup in startups:
        # Stage 1: Filter
        candidates = stage_1_filter(startup, partners)
        
        # Stage 2: Score
        scored = scorer.score(startup, candidates)
        
        # Stage 3: Explain top 5 (if LLM available)
        if llm_client:
            for match in scored[:5]:
                match["rationale"] = generate_rationale(startup, match, llm_client)
        
        # Write individual result
        slug = startup["name"].lower().replace(" ", "_")
        result = {
            "startup": {"id": startup["id"], "name": startup["name"]},
            "pipeline_stats": {
                "partners_total": len(partners),
                "stage_1_passed": len(candidates),
                "stage_2_scored": len(scored),
                "stage_3_explained": min(5, len(scored)),
            },
            "matches": scored[:20],  # Top 20
        }
        all_results.append(result)
    
    return all_results
```

---

## Caching strategy

To avoid re-encoding partners on every match:

```
outputs/
  cache/
    embeddings/
      partner_{id}.npy       # Pre-computed SBERT embedding per partner
      partner_index.json      # Mapping: partner_id → file path
```

On startup: load partner index, verify hashes haven't changed. On new partner: encode once and cache.

---

## Running the matching engine

### Prerequisites

```bash
pip install sentence-transformers scikit-learn numpy
```

### Single startup match

```bash
python match_engine.py --startup outputs/enrichment/startup_ecofarm_ai.json \
                       --partners outputs/enrichment/partners_database.json \
                       --output outputs/matches/ecofarm_ai_matches.json \
                       --top 20 \
                       --explain 5
```

### Batch match all

```bash
python match_engine.py --batch outputs/enrichment/startups/ \
                       --partners outputs/enrichment/partners_database.json \
                       --output outputs/matches/
```

---

## What this skill does NOT do

- Does not build the UI — this is backend matching logic
- Does not store match history in a database — output is JSON files
- Does not send emails — it only generates drafts
- Does not integrate with Google Calendar for meeting scheduling — that's a separate skill
- Does not handle the cold-start problem for new entities with no data — that requires manual profile creation or `profile-extraction` skill first
