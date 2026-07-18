"""MatchmakerStore — the matchmaker app's own table accessors (spec §B/§F, Seam 3).

Owns the app-domain tables (entities/edges/matches) that the platform is oblivious
to. Called from `@stage`/`AgentStageHandler` bodies via `ctx.store`, on the **same
pool** as the platform `PostgresStore` (spec §E invariant: app-write in the handler,
then the platform advance-in-txn).

Deliberately app-scoped-free: these are app tables, not platform-tenanted rows, so
they carry no `app_id`. The platform never references them.
"""
from __future__ import annotations

import json

import asyncpg


class MatchmakerStore:
    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool

    @property
    def pool(self) -> asyncpg.Pool:
        return self._pool

    # ---------- entities / edges ----------

    async def upsert_entity(self, entity_id: str, type_: str, name: str,
                            profile: dict | None = None, status: str = "seeded") -> None:
        await self._pool.execute(
            """
            INSERT INTO entities (id, type, name, profile, status)
            VALUES ($1, $2, $3, $4::jsonb, $5)
            ON CONFLICT (id) DO UPDATE
              SET type = EXCLUDED.type,
                  name = EXCLUDED.name,
                  profile = EXCLUDED.profile,
                  status = EXCLUDED.status,
                  updated_at = now()
            """,
            entity_id, type_, name, json.dumps(profile or {}), status,
        )

    async def get_entity(self, entity_id: str) -> dict | None:
        row = await self._pool.fetchrow(
            "SELECT id, type, name, profile, status FROM entities WHERE id = $1", entity_id
        )
        if row is None:
            return None
        d = dict(row)
        d["profile"] = json.loads(d["profile"]) if d["profile"] else {}
        return d

    async def upsert_edge(self, src_id: str, dst_id: str, kind: str, *,
                          dst_name: str | None = None, dst_resolved: bool = False,
                          source_url: str | None = None, payload: dict | None = None) -> None:
        """Idempotent on (src_id, dst_id, kind) — re-running enrichment cannot duplicate."""
        await self._pool.execute(
            """
            INSERT INTO edges (src_id, dst_id, kind, dst_name, dst_resolved, source_url, payload)
            VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)
            ON CONFLICT (src_id, dst_id, kind) DO UPDATE
              SET dst_name = EXCLUDED.dst_name,
                  dst_resolved = EXCLUDED.dst_resolved,
                  source_url = EXCLUDED.source_url,
                  payload = EXCLUDED.payload
            """,
            src_id, dst_id, kind, dst_name, dst_resolved, source_url,
            json.dumps(payload) if payload is not None else None,
        )

    # ---------- matches (outreach domain results) ----------

    async def list_ready_partners(self) -> list[dict]:
        """All onboarded partner entities (candidates for the rule-filter)."""
        rows = await self._pool.fetch(
            "SELECT id, type, name, profile FROM entities "
            "WHERE type = ANY($1::text[]) AND status = 'ready'",
            ["investor", "corporation", "university", "research_institution"],
        )
        out = []
        for r in rows:
            d = dict(r)
            d["profile"] = json.loads(d["profile"]) if d["profile"] else {}
            out.append(d)
        return out

    async def upsert_match(self, *, startup_id: str, partner_id: str, composite: float | None,
                           semantic: float | None, sector_overlap: float | None,
                           rationale_en: str, rationale_vi: str, trace_id: str | None = None,
                           status: str = "ranked") -> None:
        """Idempotent on (startup_id, partner_id). Latest rank wins; preserves drafts on
        a re-rank by only overwriting rank columns."""
        await self._pool.execute(
            """
            INSERT INTO matches (startup_id, partner_id, composite, semantic, sector_overlap,
                                 rationale_en, rationale_vi, trace_id, status)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
            ON CONFLICT (startup_id, partner_id) DO UPDATE
              SET composite = EXCLUDED.composite,
                  semantic = EXCLUDED.semantic,
                  sector_overlap = EXCLUDED.sector_overlap,
                  rationale_en = EXCLUDED.rationale_en,
                  rationale_vi = EXCLUDED.rationale_vi,
                  trace_id = EXCLUDED.trace_id,
                  status = EXCLUDED.status
            """,
            startup_id, partner_id, composite, semantic, sector_overlap,
            rationale_en, rationale_vi, trace_id, status,
        )

    async def get_match(self, startup_id: str, partner_id: str) -> dict | None:
        row = await self._pool.fetchrow(
            "SELECT * FROM matches WHERE startup_id = $1 AND partner_id = $2",
            startup_id, partner_id,
        )
        return dict(row) if row else None

    async def set_match_draft(self, startup_id: str, partner_id: str,
                              draft_en: str, draft_vi: str) -> None:
        await self._pool.execute(
            "UPDATE matches SET draft_en = $3, draft_vi = $4 "
            "WHERE startup_id = $1 AND partner_id = $2",
            startup_id, partner_id, draft_en, draft_vi,
        )

    async def set_match_status(self, startup_id: str, partner_id: str, status: str) -> None:
        await self._pool.execute(
            "UPDATE matches SET status = $3 WHERE startup_id = $1 AND partner_id = $2",
            startup_id, partner_id, status,
        )
