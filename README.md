# Deal-flow Matchmaker

Agent data platform for deal-flow matchmaking (problem #135, VAIC 2026 · sponsor NIC).

A **deterministic Python spine** (supervisor + Postgres) owns storage, orchestration
(event-sourced sagas), a pluggable ranking `Matcher` port, and all I/O. The fuzzy work —
enrichment, extraction, match explanation, drafting, verification — runs inside isolated
**`feynman` / `pi`** agent runtimes driven over stdio JSON-RPC. See
`docs/superpowers/specs/2026-07-18-agent-data-platform-design.md` for the full design.

## Prerequisites

- [`uv`](https://docs.astral.sh/uv/) (Python 3.12+)
- Docker + Docker Compose (Postgres 16)
- Host agent auth for the pooled runtimes: `~/.pi` and `~/.feynman` (a DeepSeek key —
  `deepseek/deepseek-v4-flash` is the pinned model). The transport lifts
  `DEEPSEEK_API_KEY` out of host auth if it isn't already exported.

Agent-driven stages cost real LLM calls. The supervisor is pinned to `deepseek-v4-flash`
with a global concurrency cap (`MAX_CONCURRENCY`) to bound spend.

## Configuration

Copy `.env.example` to `.env` and adjust:

| Var | Default | Purpose |
|-----|---------|---------|
| `DATABASE_URL` | `postgres://dealflow:dealflow@localhost:5432/dealflow` | Postgres DSN |
| `AGENT_MODEL` | `deepseek/deepseek-v4-flash` | Pinned model (all agents) |
| `MAX_CONCURRENCY` | `4` | Global cap across agent pools |
| `AGENT_TIMEOUT` | `240` | Per-turn wall clock (seconds) |
| `LEASE_SECONDS` | `300` | Job lease window — **keep `> AGENT_TIMEOUT`** (R6) |
| `MAX_ATTEMPTS` | `3` | Retry budget before dead-letter (R5) |

## Quick start (cold boot from zero)

```bash
cp .env.example .env
uv sync

# 1. Postgres (migrations apply via initdb; bootstrap also runs an idempotent runner)
docker compose up -d postgres

# 2. Seed entities + create/enqueue onboarding sagas (idempotent — safe to re-run)
uv run python scripts/bootstrap.py                 # all seed types
#   or a targeted subset:  --types startup --limit 3   |   --names enfarm,Touchstone

# 3. Advance onboarding sagas (enrich -> extract -> link -> EntityReady).
#    --drain exits once the queue empties; omit it to run continuously.
uv run python -m spine.supervisor --drain

# 4. Trigger outreach for every onboarded startup (rule-filter -> match -> draft -> verify)
uv run python scripts/outreach.py --all            # or --startup startup:enfarm-agritech

# 5. Advance the outreach sagas
uv run python -m spine.supervisor --drain

# 6. API + live dashboard
uv run uvicorn api.app:app --port 8000             # dashboard at http://localhost:8000
```

`POST /runs` (`{"startup_id": ...}` or `{"all": true}`) only **enqueues** outreach sagas —
a supervisor must be running to actually advance them (the API never touches agents). The
dashboard polls every 3s, so a live `python -m spine.supervisor` run is watchable on screen.

The `api` service is also containerized (`docker compose up api` builds `api/Dockerfile`);
the supervisor and agent pools always run on the host via `LocalProcessLauncher`.

## Reset

```bash
docker compose down -v     # drops the pgdata volume — full wipe (R13)
```

## Hardening & recovery (Phase 4)

The spine is a **reconciler**, not the record — Postgres holds desired + leased state.

- **Crash recovery** — a job is leased with an expiry (`LEASE_SECONDS`). A worker that
  dies mid-job never renews its lease; the reclaim loop requeues it (`status='ready'`,
  `leased_by=NULL`) and a replacement picks it up. `close()` SIGKILLs the whole child
  process group so a feynman shim's node child can't keep spending.
- **No double effects** — `UNIQUE(saga_id, step, target_id)` on `artifacts` (latest-wins
  upsert) means a reclaimed/double-run job cannot create a second row;
  `UNIQUE(saga_id, stage, target_id)` on `jobs` (R5) guards double-dispatch.
- **Idempotency** — deterministic entity slugs `{type}:{slug(name)}` (R9) make
  `bootstrap.py` and the `link` stage safe to re-run: no duplicate entities, sagas, jobs,
  or `edges`.
- **Dead-letter** — a retryable sub-job (draft/verify loop) that exhausts `MAX_ATTEMPTS`
  is marked `dead` and a `DraftDeadLettered` milestone is appended (R5).
- **Session hygiene** — pooled workers reset with `{"type":"new_session"}` between jobs
  (R7); the current supervisor goes further, spawning a fresh process per job (N=1) so
  warm context can't bleed across targets.

## Tests

```bash
docker compose up -d postgres      # tests need a reachable Postgres (else they skip)
uv run pytest -q
```

Crash-recovery, idempotency, dead-letter, and session-hygiene coverage lives in
`tests/test_crash_recovery.py` and `tests/test_idempotency.py`.
