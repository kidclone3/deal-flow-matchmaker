# Shared authoring spec — Deal-flow Matchmaker skills

You are authoring ONE skill in a set of 8 for building the **Deal-flow Matchmaker**: an
LLM-native platform that matches startups to corporations, universities, research institutions,
and investment funds, drafts grounded personalised outreach, and auto-schedules meetings.

Source of truth for patterns: `.claude/patterns/market-entry-secrets.md` (repo root, one level up
from `claude_skills/`). Read the sections assigned to you before writing.

## Hard rules

1. **Stack-agnostic.** Describe patterns (matching, grounding, funnel, scheduler, etc.) without
   pinning a specific database, runtime, or frontend framework. Refer to "the datastore", "the
   synthesis LLM", "an edge/serverless function", "a vector index" generically. You MAY mention
   that these patterns originate in a Postgres+RLS / Deno / React codebase as provenance, but the
   guidance itself must not require those choices.
2. **Deterministic logic → real Python.** Anything that must be exact and testable (scoring,
   availability intersection, claim checking, state transitions, model routing, PII scanning,
   slop detection, taxonomy validation) goes in a runnable `scripts/*.py` with a colocated
   `test_*.py` using **pytest** (or `python -m unittest` — pytest preferred). The LLM decides; the
   Python computes. Scripts must run on stdlib only (no third-party deps) and target Python 3.11+.
3. Each script must be importable AND runnable as a CLI (`python script.py --help`) where it makes
   sense. Keep functions pure where possible so tests are trivial.
4. Explain the WHY. These skills exist to transmit hard-won lessons. For every rule, say what
   breaks if you ignore it — cite the pain points in §9 of the pattern doc. Avoid walls of
   ALL-CAPS MUSTs; reframe as reasoning. (Follow the skill-creator writing-style guidance.)

## SKILL.md format

Frontmatter (YAML), then markdown body:

```
---
name: <kebab-case, matches folder name>
description: <2-4 sentences. What it does AND when to trigger. Be a little "pushy" about
  triggering — name the concrete contexts/phrases that should invoke it, since skills tend to
  undertrigger. Mention it's for the Deal-flow Matchmaker.>
---

# <Title>

<1-2 sentence purpose + provenance pointer to the pattern doc section(s).>

## When to use this
## Core principles (the why)
## <domain workflow sections>
## Deterministic helpers (scripts/)   <- describe each script, its CLI, and when to run it
## Pitfalls this prevents             <- map to pattern-doc §9 pain points by number
## References                          <- point to references/*.md for deep dives if you add them
```

Keep SKILL.md focused and ideally under ~400 lines. Push deep material into `references/*.md`.

## Layout for your skill

```
claude_skills/<skill-name>/
├── SKILL.md
├── scripts/
│   ├── <thing>.py
│   └── test_<thing>.py
└── references/           (optional, for deep dives / long tables)
    └── *.md
```

## Verification you must do

Run your own tests before finishing: `cd claude_skills/<skill-name>/scripts && python -m pytest -q`
(fallback `python -m unittest`). Report the pass count. Do NOT return until tests pass.

## Australian English in any user-facing copy examples ("personalised", "organisation").
