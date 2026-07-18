-- 004_founder_portal.sql — local founder portal identity, ownership and review loop.

CREATE TABLE IF NOT EXISTS users (
  id            UUID PRIMARY KEY,
  email         TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('founder', 'nic_operator')),
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_idx ON users ((lower(email)));

CREATE TABLE IF NOT EXISTS sessions (
  token_hash      TEXT PRIMARY KEY,
  user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  csrf_token_hash TEXT NOT NULL,
  expires_at      TIMESTAMPTZ NOT NULL,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_seen_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions (user_id);
CREATE INDEX IF NOT EXISTS sessions_expiry_idx ON sessions (expires_at);

CREATE TABLE IF NOT EXISTS entity_owners (
  entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  user_id   UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (entity_id, user_id),
  UNIQUE (user_id)
);

CREATE TABLE IF NOT EXISTS profile_revisions (
  id            BIGSERIAL PRIMARY KEY,
  entity_id     TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  actor_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
  source_type   TEXT NOT NULL,
  payload       JSONB NOT NULL,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS profile_revisions_entity_idx
  ON profile_revisions (entity_id, created_at DESC);

CREATE TABLE IF NOT EXISTS founder_research_runs (
  id            UUID PRIMARY KEY,
  startup_id    TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  requested_by  UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  mode          TEXT NOT NULL CHECK (mode IN ('snapshot', 'agent')),
  status        TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
  source_count  INT NOT NULL DEFAULT 0,
  error         TEXT,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS founder_research_runs_startup_idx
  ON founder_research_runs (startup_id, created_at DESC);

ALTER TABLE matches ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'agent';
ALTER TABLE matches ADD COLUMN IF NOT EXISTS confidence REAL;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS score_breakdown JSONB;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS risk_en TEXT;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS risk_vi TEXT;

CREATE TABLE IF NOT EXISTS intro_requests (
  id              UUID PRIMARY KEY,
  startup_id      TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  match_id        BIGINT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  requested_by    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  founder_message TEXT,
  status          TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'approved', 'rejected')),
  reviewed_by     UUID REFERENCES users(id) ON DELETE SET NULL,
  review_note     TEXT,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (startup_id, match_id)
);
CREATE INDEX IF NOT EXISTS intro_requests_status_idx
  ON intro_requests (status, created_at DESC);
