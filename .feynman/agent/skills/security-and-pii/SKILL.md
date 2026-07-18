---
name: security-and-pii
description: >-
  Access-control and personal-data discipline for the Deal-flow Matchmaker — the
  platform matching startups to corporations, universities, research institutions,
  and investment funds under a government sponsor. Use this WHENEVER you touch
  anything security- or contact-data-adjacent: adding a datastore table or write
  path, wiring a public form/intake, enforcing a tier/plan/role/capability,
  handling a payment or other webhook, authenticating a cron→function call,
  importing or seeding partner/investor/academic records, committing CSVs or
  fixtures, or feeding text into an embedding/LLM context. Trigger on phrases like
  "add a table", "let users submit", "check the plan/role", "webhook", "seed data",
  "import contacts", "public view", "erase a user", "scrub PII". If contact data
  or an access boundary is in scope, load this first — it owns the rules that,
  ignored, burn the sponsor's credibility.
allowed-tools: Bash, read, write, edit
---

# Security & PII

Access-control patterns and personal-data handling for the Deal-flow Matchmaker.
The product's output is outreach to real corporations, VCs, and academics on behalf
of a government sponsor (NIC), so mishandled contact data or a leaky access boundary
is an existential trust failure, not a bug. Provenance: pattern doc
`.claude/patterns/market-entry-secrets.md` §6 (security + data-handling), §2.3
(trust boundary / counts-only telemetry), and §9 pain points #2, #4, #11.

## When to use this

Reach for this skill before you:

- add a table or any client-reachable write path to the datastore;
- build a public submission funnel (partner suggestion, startup intake, contact form);
- enforce a plan/tier/role/capability, or read "what is this user allowed to do";
- accept a webhook (payments, calendar, email replies) or wire a cron→function call;
- import, seed, enrich, or fixture any partner / investor / academic / contact records;
- put entity text into an embedding index or an LLM prompt;
- expose directory data through a "public" view or API;
- implement account bootstrap (creating the rows a new user needs).

These are the moments the reference project got burned. Each rule below says what breaks.

## Core principles (the why)

1. **The client is hostile until the server proves otherwise.** Anything the browser
   sends — role, tier, plan, "I'm an admin" — is a claim, not a fact. Every capability
   decision is made server-side against the datastore. The reference project let the
   client trust its own tier and shipped a real paywall bypass: pay a cheap lead price,
   receive enterprise output (pain #2 / AUD-005). One trusted client claim = one bypass.

2. **Deny by default, allow by a small validated allowlist.** Writes belong to a
   privileged (service) role. Public write access is a short, explicit, individually
   justified list of funnels, each constrained *at the data boundary*. A schema dump
   can't represent grants, so a broad default grant hides in plain sight until someone
   finds it.

3. **Real contact data never enters the repo.** Not CSVs, not seed SQL, not fixtures,
   not "just for testing." The reference repo committed ~750 people's emails + LinkedIn
   URLs + AI profiling and 147 more emails in a seed file — to a *public* repo and its
   history (pain #4 / §6.3). Git history is forever; a leaked academic's or founder's
   details under a government banner is a headline. Synthetic data only; real data loads
   at runtime through a privileged path.

4. **Be deliberate about what crosses the trusted boundary.** Data that rides past an
   access gate (metadata, telemetry, "public" views, LLM context) must be scrubbed to
   what the recipient is allowed to see. The reference verifier stores *counts* of
   flagged claims, never the raw strings, precisely because that metadata crosses the
   gating boundary (§2.3).

5. **Critical-path bootstrap must fail loud.** A blanket "swallow all errors" around the
   logic that provisions a new account leaves users in silently-broken state (pain #11).
   Catch narrowly; let the unexpected surface.

## Access control everywhere

Model every store as **deny-by-default**: row-level access rules on, and
insert/update/delete revoked from anonymous and ordinary authenticated callers unless a
rule explicitly grants them. Treat the privileged/service role as the only default
writer; app code writes through it, not through the user's session.

The reference project learned that the datastore's *default* grant is broad, and a
schema definition doesn't show grants — so they added a dedicated "grant lockdown" step
that revokes write access table-by-table, independent of the row-rules. Do the same:
make the lockdown an explicit, reviewable artefact, not an assumption.

### The public-INSERT allowlist (small, and validated at the data boundary)

Some funnels genuinely need anonymous writes — a "suggest a partner" form, a startup
intake, a contact request. Keep that list short and enforce constraints **in the
datastore's write rule**, not only in the form, because the form is trivially bypassed:

- a real-email shape check (e.g. the value contains an `@` with text either side);
- a maximum length on free-text / blob fields (e.g. a JSON payload capped at ~20k chars)
  so the funnel can't be used to dump or to run up cost;
- only the columns that funnel needs are writable; everything else stays privileged.

If you can't state the inline constraint for a new public-write table, it doesn't get
public write. The scanner below (`pii_scan.py`) is the commit-time complement — it stops
real data arriving through a *developer*, the write rules stop it arriving through a *user*.

## Server-side entitlement & capability enforcement

Put the enforcement at a single server-side choke point and make the client incapable of
influencing it:

- **Gate on the server, strip on the server.** If a plan controls which sections/partners
  a user sees, a server routine produces the gated payload — the client never receives the
  gated content and filters it in the browser. The reference bypass existed because the
  client held the full payload and trusted its own tier to hide parts of it.
- **Never trust a client-supplied role, tier, or capability.** Derive it server-side from
  the datastore keyed on the authenticated identity.
- **Refunds / downgrades revoke.** Entitlement is current state, not a one-time flip.

For the Matchmaker specifically: whether a startup may trigger outreach, how many partner
matches it sees, and whether it can auto-send are all capability decisions — resolve each
server-side per request.

## Role checks against the datastore, not the token

Do admin/moderator/operator checks by looking the role up server-side against the
datastore for the authenticated identity — in the access rule via a definer-rights helper
(so the check itself isn't subject to the caller's row visibility), and again in any
privileged function via a `requireAdmin`-style guard that validates the token server-side
*and* confirms the role. A role baked into a client token or request body is a claim; only
a server-side lookup is authority.

## Webhook idempotency (signature-verify, then claim-first)

External senders (payment processor, calendar, email provider) retry, duplicate, and
occasionally forge. The reliable shape:

1. **Verify the signature on the raw body** — before any parsing, and against the exact
   bytes received. Reframing/parsing first breaks the signature and invites forgery.
2. **Log the event with a `received` → `processed` lifecycle and claim first**: record the
   event id, do the work, and mark `processed` **only after the work succeeds**. The
   reference project once marked processed *before* the upsert; a first-attempt failure
   then made every retry short-circuit as "already done" — the customer was charged and
   never upgraded (pain #7 / R2).
3. **A reconcile pass replays stuck rows** on a schedule so a transient failure self-heals
   instead of silently stranding a user.

Ordering is the whole lesson: *do the work, then claim it done.*

## Internal-secret auth for cron→function calls

Scheduled jobs that call an internal function (reconcile sweeps, embedding refresh, the
scheduler's reminder tick) authenticate with a shared internal secret carried out of band
(e.g. an `x-internal-secret` header sourced from a secrets vault), with a sensible
fallback secret so standing up a new job doesn't strictly require minting a new one. The
function rejects the call if the secret is absent or wrong. This keeps internal endpoints
off the public-auth path without exposing them to the world.

## PII discipline (the expensive lesson)

The Matchmaker's core asset — contact data for corporations, academics, and investors — is
exactly the data that, mishandled, ends the sponsor relationship. Non-negotiables:

- **Never commit real contact data.** Synthetic fixtures only (allowlisted synthetic
  domains like `example.com`). Real records load at runtime through a privileged path with
  a service credential — never from a file in the tree. Run `pii_scan.py` as a pre-commit
  gate so this is enforced, not remembered.
- **Keep PII columns separate from matchable columns and access-gate them.** A partner's
  `capability_tags`/`sector_tags` are matchable and broadly readable; their
  `contact_email`/`linkedin_url`/phone live behind an access rule. Expose directory data
  through **PII-safe public views** that select only non-PII columns — and *verify the
  view's access rules*: the reference project's "public" views leaked email through an
  always-true rule and an un-revoked grant (§6.3, findings S1/S2). A view named `_public`
  is not automatically safe; prove it.
- **Scrub PII before it enters an embedding or LLM context.** Content that gets embedded or
  sent to the synthesis model must pass through a strip step first, so personal details
  can't be memorised into a vector index or echoed into a draft. The outreach draft may
  reference only facts the recipient is entitled to see.
- **Plan a GDPR/erasure + export path from day one.** A person can demand removal from the
  partner database, and a corporation can demand a copy. The reference project has *no*
  erasure path (audit finding S4) and retrofitting one across a live datastore + a vector
  index + LLM caches is far harder than designing for it. Decide now where a person's data
  lives so "delete this person everywhere" is a bounded, testable operation.

## Don't blanket-swallow bootstrap failures

When a new user (or a new startup/partner record) is created, downstream rows usually must
be provisioned — profile, default role, default plan, initial pipeline state. Wrapping that
provisioning in a catch-all that logs and continues means a failure leaves the account
half-created and the user stuck, invisibly (pain #11). Catch the specific, expected
condition (e.g. "row already exists" on a retry) and let anything else surface loudly so
it's fixed, not accumulated as broken account state.

## Deterministic helpers (scripts/)

### `scripts/pii_scan.py` — commit-time PII gate

A stdlib-only scanner that detects likely-real personal data — email addresses, LinkedIn
profile URLs (`linkedin.com/in/...`), and phone-number patterns — and reports each hit as
`path:line: kind: value`, exiting nonzero when anything is found so it can **block a
commit**. Synthetic domains (`example.com` and friends) are allowlisted; extend the list
with `--allow` for your own sandbox domains. Digit-count filtering keeps ISO dates and
small counts/ids from tripping the phone rule.

- **Importable:** `scan_text(text, allowlist=..., path=...)` and `scan_paths(paths, ...)`
  return `Finding(kind, value, line, path)` records.
- **CLI:** `python pii_scan.py FILE ...`, `--staged` (scan git-staged files), `-` (read
  paths from stdin — e.g. `git diff --cached --name-only | python pii_scan.py -`),
  `--allow DOMAIN` (repeatable), `--help`.
- **Run it:** as a pre-commit hook, and in CI over the diff. The LLM decides how to remedy
  a finding; the script decides, deterministically, whether real PII is present.

Tests: `cd claude_skills/security-and-pii/scripts && python -m pytest -q` (15 tests:
clean text, real email + LinkedIn, synthetic allowlist, phone patterns, ISO-date/short-id
non-matches, file+line reporting, and CLI exit codes).

## Pitfalls this prevents

Mapped to pattern doc §9:

- **#2 — client-trusted entitlements → bypass.** Server-side gating/stripping and role
  lookups against the datastore mean a forged client claim buys nothing.
- **#4 — real PII committed to a public repo.** The commit-time scanner + "synthetic only,
  load real data at runtime" rule keep contact data out of git and its history.
- **#7 — webhook dedup written before the work.** Signature-verify the raw body and claim
  processed only after success, with a reconcile sweep for stuck rows.
- **#11 — blanket exception swallowing bootstrap failures.** Catch narrowly so a failed
  account provisioning surfaces instead of leaving silently-broken state.
- Also guards the §6.3 view-leak class (S1/S2): PII-safe views whose access rules are
  actually verified, and the §2.3 boundary rule (counts-only telemetry across a gate).

## References

- `.claude/patterns/market-entry-secrets.md` — §6 (security patterns + PII rules),
  §2.3 (trust boundary), §9 (pain points #2, #4, #7, #11).
- Sibling skills own adjacent territory: the entity data model (PII-separated schema +
  public views), the outreach funnel (webhook/activity-event backbone), and the matching
  engine (what is safe to expose in a match reason).
