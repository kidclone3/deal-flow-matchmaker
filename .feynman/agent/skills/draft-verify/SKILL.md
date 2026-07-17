---
name: draft-verify
description: LLM-as-judge quality gate for outreach drafts. Verifies a generated bilingual (Vietnamese/English) introduction email against the source facts before it is marked draft_ready. Checks that every claim is grounded, no PII about individuals leaks, both languages are correct, and no meeting time is invented. Use as the final `verify` step of the outreach saga; on failure it returns actionable issues that drive a draft regeneration.
allowed-tools: read
---

# Draft Verify

The automated safeguard that replaces the human approval gate (spec §7, §13.4). A draft
is trustworthy for a fully-automated pipeline only if it is provably grounded in the
source profile. This skill is the `verify` step of the outreach saga: it judges a draft
and either approves it (`pass: true`) or rejects it with concrete issues that the spine
feeds back into a `draft` retry (R5).

## When to use

- Immediately after the `draft` step produces a bilingual outreach email.
- Before any match is marked `status='draft_ready'`.
- Re-run after a regeneration to confirm the issues were fixed.

## What you are given

- The **source of truth**: the startup profile, the partner profile, and the analyst
  match rationale. These are the ONLY facts the draft may rely on.
- The **drafts to review**: an English draft and a Vietnamese draft.

## The four checks (all must pass)

| Check | Passes when | Fails when |
|-------|-------------|------------|
| `facts_grounded` | Every claim about the startup/partner traces to the source | Invented metrics, funding amounts, customers, awards, or history |
| `no_pii` | No personal data about any individual | Names a person's DOB, ID/passport, personal phone/address |
| `language_ok` | English draft is English; Vietnamese draft is natural Vietnamese; same intent | Wrong language, machine-broken Vietnamese, or the two drafts diverge in meaning |
| `no_invented_times` | Uses a non-time CTA ("NIC will coordinate a time") | Proposes a specific date, time, or meeting slot (R15) |

Be strict. A single failed check means `pass: false`. When you reject, write issues that
are **concrete and actionable** — name the offending phrase and what to do — because they
are fed verbatim into the next draft attempt.

## Output contract (R3)

Reply with **ONLY** a single fenced ```json block — no prose before or after:

```json
{
  "pass": false,
  "checks": {
    "facts_grounded": false,
    "no_pii": true,
    "language_ok": true,
    "no_invented_times": true
  },
  "issues": [
    "Draft claims the startup 'raised $5M Series A' but the source lists no funding figure — remove it.",
    "English draft says 'let's meet Tuesday at 3pm' — replace with a non-time CTA."
  ]
}
```

On approval, return `"pass": true`, all checks `true`, and `"issues": []`.

## What this skill does NOT do

- It does not rewrite the draft — it only judges and reports. Regeneration is a separate
  `draft` retry driven by the spine.
- It does not send anything. `send`/`schedule` are WIP seams (spec §12).
