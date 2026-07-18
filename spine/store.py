"""Thin compatibility shim over the split stores (Phase 3, Seam 3).

The store has been cleaved into a PLATFORM adapter
(`spindle.adapters.postgres_store.PostgresStore` — jobs/events/sagas/artifacts,
every method `app_id`-scoped) and an APP accessor
(`apps.matchmaker.store.MatchmakerStore` — entities/edges/matches). This shim keeps
the pre-cleave `spine.store.Store` API intact — same method names and signatures —
by delegating to both sub-stores over one shared pool, hard-wiring
``app_id='matchmaker'`` for the single legacy app.

It exists purely so nothing breaks mid-cleave: the supervisor, sagas, outreach,
API, and the North Star harness keep calling `Store` unchanged until Phase 5
rewires them onto the split stores directly and deletes this file.
"""
from __future__ import annotations

from typing import Awaitable, Callable

import asyncpg

from apps.matchmaker.store import MatchmakerStore
from spindle.adapters.postgres_store import JOBS_CHANNEL, PostgresStore

from . import config

__all__ = ["Store", "JOBS_CHANNEL"]

APP_ID = "matchmaker"


class Store:
    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool
        self._platform = PostgresStore(pool)
        self._app = MatchmakerStore(pool)

    @classmethod
    async def connect(cls, dsn: str | None = None, *, min_size: int = 1,
                      max_size: int = 10) -> "Store":
        pool = await asyncpg.create_pool(
            dsn or config.DATABASE_URL, min_size=min_size, max_size=max_size
        )
        return cls(pool)

    async def close(self) -> None:
        await self._pool.close()

    # ---------- entities / edges (app) ----------

    async def upsert_entity(self, entity_id: str, type_: str, name: str,
                            profile: dict | None = None, status: str = "seeded") -> None:
        await self._app.upsert_entity(entity_id, type_, name, profile, status)

    async def get_entity(self, entity_id: str) -> dict | None:
        return await self._app.get_entity(entity_id)

    async def upsert_edge(self, src_id: str, dst_id: str, kind: str, *,
                          dst_name: str | None = None, dst_resolved: bool = False,
                          source_url: str | None = None, payload: dict | None = None) -> None:
        await self._app.upsert_edge(src_id, dst_id, kind, dst_name=dst_name,
                                    dst_resolved=dst_resolved, source_url=source_url,
                                    payload=payload)

    # ---------- artifacts / events (platform) ----------

    async def record_artifact(self, saga_id: str, step: str, payload: dict, *,
                              entity_id: str | None = None, target_id: str = "",
                              trace_id: str | None = None) -> None:
        await self._platform.record_artifact(APP_ID, saga_id, step, payload,
                                             entity_id=entity_id, target_id=target_id,
                                             trace_id=trace_id)

    async def get_artifact(self, saga_id: str, step: str, target_id: str = "") -> dict | None:
        return await self._platform.get_artifact(APP_ID, saga_id, step, target_id)

    async def record_event(self, saga_id: str, seq: int, kind: str,
                           payload: dict | None = None, *, trace_id: str | None = None) -> None:
        await self._platform.record_event(APP_ID, saga_id, seq, kind, payload,
                                          trace_id=trace_id)

    # ---------- jobs (platform) ----------

    async def enqueue_job(self, saga_id: str, stage: str, *, target_id: str = "",
                          agent: str | None = None, input_ref: dict | None = None,
                          trace_id: str | None = None) -> int | None:
        return await self._platform.enqueue_job(APP_ID, saga_id, stage, target_id=target_id,
                                                agent=agent, input_ref=input_ref,
                                                trace_id=trace_id)

    async def acquire_job(self, worker_id: str, stages: list[str], *,
                          lease_seconds: int | None = None) -> asyncpg.Record | None:
        return await self._platform.acquire_job(worker_id, stages, app_id=APP_ID,
                                                lease_seconds=lease_seconds)

    async def reclaim_expired_leases(self) -> int:
        return await self._platform.reclaim_expired_leases(app_id=APP_ID)

    async def complete_job(self, job_id: int) -> None:
        await self._platform.complete_job(job_id)

    async def fail_job(self, job_id: int, *, max_attempts: int = 3) -> str:
        return await self._platform.fail_job(job_id, max_attempts=max_attempts)

    async def rearm_job(self, job_id: int, verify_feedback: dict) -> None:
        await self._platform.rearm_job(job_id, verify_feedback)

    # ---------- sagas (platform) ----------

    async def create_saga(self, saga_id: str, type_: str, subject_id: str | None, *,
                          current_step: str | None = None, trace_id: str | None = None) -> None:
        await self._platform.create_saga(APP_ID, saga_id, type_, subject_id,
                                         current_step=current_step, trace_id=trace_id)

    async def finish_stage(self, *, job_id: int, saga_id: str, event_kind: str,
                           saga_step: str, saga_status: str = "running",
                           event_payload: dict | None = None, trace_id: str | None = None,
                           next_stage: str | None = None, next_target_id: str = "",
                           next_agent: str | None = None,
                           next_input_ref: dict | None = None) -> None:
        await self._platform.finish_stage(
            APP_ID, job_id=job_id, saga_id=saga_id, event_kind=event_kind,
            saga_step=saga_step, saga_status=saga_status, event_payload=event_payload,
            trace_id=trace_id, next_stage=next_stage, next_target_id=next_target_id,
            next_agent=next_agent, next_input_ref=next_input_ref,
        )

    async def get_saga(self, saga_id: str) -> dict | None:
        return await self._platform.get_saga(APP_ID, saga_id)

    async def set_saga_status(self, saga_id: str, status: str,
                              *, current_step: str | None = None) -> None:
        await self._platform.set_saga_status(APP_ID, saga_id, status, current_step=current_step)

    async def count_active_jobs(self, saga_id: str, stages: list[str]) -> int:
        return await self._platform.count_active_jobs(APP_ID, saga_id, stages)

    async def get_job_row(self, saga_id: str, stage: str, target_id: str = "") -> dict | None:
        return await self._platform.get_job_row(APP_ID, saga_id, stage, target_id)

    # ---------- DAG transitions (platform) ----------

    async def complete_and_fanout(self, *, job_id: int, saga_id: str, event_kind: str,
                                  event_payload: dict | None, saga_step: str,
                                  next_jobs: list[dict], saga_status: str = "running",
                                  trace_id: str | None = None) -> None:
        await self._platform.complete_and_fanout(
            APP_ID, job_id=job_id, saga_id=saga_id, event_kind=event_kind,
            event_payload=event_payload, saga_step=saga_step, next_jobs=next_jobs,
            saga_status=saga_status, trace_id=trace_id,
        )

    async def reject_and_rearm(self, *, verify_job_id: int, draft_job_id: int, saga_id: str,
                               feedback: dict, trace_id: str | None = None) -> None:
        await self._platform.reject_and_rearm(
            APP_ID, reject_job_id=verify_job_id, retry_job_id=draft_job_id,
            retry_stage="draft", saga_id=saga_id, feedback=feedback,
            event_kind="VerifyRejected", trace_id=trace_id,
        )

    async def dead_letter(self, *, job_ids: list[int], saga_id: str,
                          event_payload: dict | None, trace_id: str | None = None) -> None:
        await self._platform.dead_letter(
            APP_ID, job_ids=job_ids, saga_id=saga_id, event_payload=event_payload,
            event_kind="DraftDeadLettered", trace_id=trace_id,
        )

    # ---------- matches (app) ----------

    async def list_ready_partners(self) -> list[dict]:
        return await self._app.list_ready_partners()

    async def upsert_match(self, *, startup_id: str, partner_id: str, composite: float | None,
                           semantic: float | None, sector_overlap: float | None,
                           rationale_en: str, rationale_vi: str, trace_id: str | None = None,
                           status: str = "ranked") -> None:
        await self._app.upsert_match(
            startup_id=startup_id, partner_id=partner_id, composite=composite,
            semantic=semantic, sector_overlap=sector_overlap, rationale_en=rationale_en,
            rationale_vi=rationale_vi, trace_id=trace_id, status=status,
        )

    async def get_match(self, startup_id: str, partner_id: str) -> dict | None:
        return await self._app.get_match(startup_id, partner_id)

    async def set_match_draft(self, startup_id: str, partner_id: str,
                              draft_en: str, draft_vi: str) -> None:
        await self._app.set_match_draft(startup_id, partner_id, draft_en, draft_vi)

    async def set_match_status(self, startup_id: str, partner_id: str, status: str) -> None:
        await self._app.set_match_status(startup_id, partner_id, status)

    # ---------- workers / usage (platform, shared control plane) ----------

    async def register_worker(self, worker_id: str, *, agent_type: str, runtime: str,
                              boot_epoch: str, pid: int | None = None,
                              status: str = "busy", current_job_id: int | None = None) -> None:
        await self._platform.register_worker(
            worker_id, agent_type=agent_type, runtime=runtime, boot_epoch=boot_epoch,
            pid=pid, status=status, current_job_id=current_job_id,
        )

    async def set_worker_status(self, worker_id: str, status: str) -> None:
        await self._platform.set_worker_status(worker_id, status)

    async def record_usage(self, *, agent: str, runtime: str | None, model: str | None,
                           tokens_in: int | None, tokens_out: int | None,
                           cache_read: int | None, cache_write: int | None,
                           cost_usd: float | None, trace_id: str | None = None,
                           saga_id: str | None = None, job_id: int | None = None) -> None:
        await self._platform.record_usage(
            agent=agent, runtime=runtime, model=model, tokens_in=tokens_in,
            tokens_out=tokens_out, cache_read=cache_read, cache_write=cache_write,
            cost_usd=cost_usd, trace_id=trace_id, saga_id=saga_id, job_id=job_id,
        )

    # ---------- LISTEN/NOTIFY (platform) ----------

    async def listen(self, callback: Callable[[str], Awaitable[None] | None]) -> asyncpg.Connection:
        return await self._platform.listen(callback)

    # ---------- raw access (supervisor / tests) ----------

    @property
    def pool(self) -> asyncpg.Pool:
        return self._pool
