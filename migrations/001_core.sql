-- 001_core.sql — platform artifact blackboard (spec §5.1 + §14, R6/R10).
-- The generic per-step agent-output store (blackboard cells / audit trail). App-domain
-- tables (entities/edges/matches) moved to apps/matchmaker/migrations/ (Phase 5, Seam 3);
-- the platform is oblivious to them. 004 scopes artifacts by app_id.

-- raw agent outputs (blackboard cells / audit trail)
CREATE TABLE IF NOT EXISTS artifacts (
  id          BIGSERIAL PRIMARY KEY,
  saga_id     TEXT NOT NULL,
  step        TEXT NOT NULL,
  entity_id   TEXT,                             -- subject entity (informational)
  target_id   TEXT NOT NULL DEFAULT '',         -- R6: per-entity / per-match target; '' for whole-saga steps
  trace_id    TEXT,                             -- R10
  payload     JSONB NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (saga_id, step, target_id)             -- R6: upsert latest-wins; reclaim/double-run cannot fork rows
);
