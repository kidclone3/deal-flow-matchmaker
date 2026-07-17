"""Supervisor skeleton — the reconciler (spec §5.2, §5.3).

Postgres is the source of truth for desired + leased state; the supervisor is a
reconciler, not the record. This Phase-0 skeleton wires the loop shape:
  - reconcile_on_boot: adopt survivors, kill prior-epoch orphans, reclaim leases
  - a periodic lease-reclaim + heartbeat tick
  - a scheduler loop that leases ready jobs and dispatches them (dispatch is
    filled in Phase 1/2 with real agent pools)

Entrypoint: `python -m spine.supervisor` (R4).
"""
from __future__ import annotations

import asyncio
import os
import signal
import uuid

from . import config, pools, sagas, telemetry
from .store import Store
from .transport import LocalProcessLauncher, ProcessDied

log = telemetry.get_logger("supervisor")


class Supervisor:
    def __init__(self, store: Store, *, boot_epoch: str | None = None,
                 reclaim_interval: float = 3.0, launcher: LocalProcessLauncher | None = None,
                 specs_path: str = pools.DEFAULT_PATH):
        self.store = store
        self.boot_epoch = boot_epoch or uuid.uuid4().hex
        self.reclaim_interval = reclaim_interval
        if launcher is None:
            # Contain agent `write`-tool scratch in a gitignored dir (feynman discovers
            # its skills globally, so cwd only affects tool working directory).
            scratch = os.path.join(os.getcwd(), ".agent-scratch")
            os.makedirs(scratch, exist_ok=True)
            launcher = LocalProcessLauncher(cwd=scratch)
        self.launcher = launcher
        self.specs = pools.load_specs(specs_path)
        self.by_stage = pools.specs_by_stage(self.specs)
        self._sem = asyncio.Semaphore(config.MAX_CONCURRENCY)
        self._stop = asyncio.Event()

    async def reconcile_on_boot(self) -> None:
        """Read non-dead workers; prior-epoch rows are orphans → mark dead and
        reclaim their leases. (Killing OS orphans lands with real pools.)"""
        async with self.store.pool.acquire() as conn:
            orphans = await conn.fetch(
                "SELECT worker_id, pid FROM workers "
                "WHERE status <> 'dead' AND boot_epoch <> $1",
                self.boot_epoch,
            )
            if orphans:
                await conn.execute(
                    "UPDATE workers SET status = 'dead' "
                    "WHERE status <> 'dead' AND boot_epoch <> $1",
                    self.boot_epoch,
                )
        reclaimed = await self.store.reclaim_expired_leases()
        log.info("reconcile_on_boot", boot_epoch=self.boot_epoch,
                 orphans=len(orphans), leases_reclaimed=reclaimed)

    async def _reclaim_loop(self) -> None:
        while not self._stop.is_set():
            n = await self.store.reclaim_expired_leases()
            if n:
                log.info("leases_reclaimed", count=n)
            try:
                await asyncio.wait_for(self._stop.wait(), self.reclaim_interval)
            except asyncio.TimeoutError:
                pass

    async def _schedule_loop(self) -> None:
        """Competing-consumer scheduler: lease ready onboarding jobs and dispatch each
        as a bounded background task (global cap = MAX_CONCURRENCY). Woken by
        LISTEN/NOTIFY; falls back to a poll so nothing stalls if a notify is missed."""
        wake = asyncio.Event()
        conn = await self.store.listen(lambda _payload: wake.set())
        active: set[asyncio.Task] = set()
        try:
            while not self._stop.is_set():
                if len(active) >= config.MAX_CONCURRENCY:
                    await asyncio.sleep(0.1)
                    continue
                job = await self.store.acquire_job(
                    worker_id=f"sup:{self.boot_epoch}", stages=sagas.ONBOARDING_STAGES,
                )
                if job is None:
                    wake.clear()
                    try:
                        await asyncio.wait_for(wake.wait(), 0.5)
                    except asyncio.TimeoutError:
                        pass
                    continue
                t = asyncio.create_task(self._dispatch(job))
                active.add(t)
                t.add_done_callback(active.discard)
        finally:
            if active:
                await asyncio.gather(*active, return_exceptions=True)
            await self.store.pool.release(conn)

    async def _dispatch(self, job) -> None:
        job_id, stage = job["id"], job["stage"]
        telemetry.bind(job_id=job_id, saga_id=job["saga_id"],
                       trace_id=job["trace_id"], stage=stage)
        try:
            if stage in sagas.AGENT_STAGES:
                await self._run_agent_stage(job)
            elif stage == "link":
                log.info("link_stage", target_id=job["target_id"])
                await sagas.link(self.store, job)
                log.info("entity_ready", target_id=job["target_id"])
            else:
                log.warning("unknown_stage", stage=stage)
                await self.store.fail_job(job_id)
        except ProcessDied as e:
            log.warning("agent_process_died", error=str(e))
            await self.store.fail_job(job_id)
        except Exception as e:
            log.error("dispatch_error", error=repr(e))
            await self.store.fail_job(job_id)
        finally:
            telemetry.clear()

    async def _run_agent_stage(self, job) -> None:
        """Pool-select → fresh RPC process → prompt → validate JSON (R3) → persist +
        advance. A fresh process per job is the R7 session-hygiene fallback (N=1),
        guaranteeing isolation between crawl targets without warm-context bleed."""
        stage = job["stage"]
        job_id = job["id"]
        spec = self.by_stage[stage]
        worker_id = f"{spec.name}:{self.boot_epoch}:{job_id}"
        prompt = await sagas.build_prompt(stage, job, self.store)

        async with self._sem:
            ch = await self.launcher.spawn(spec, worker_id)
            pid = ch._proc.pid if ch._proc else None
            await self.store.register_worker(
                worker_id, agent_type=spec.name, runtime=spec.runtime,
                boot_epoch=self.boot_epoch, pid=pid, status="busy",
                current_job_id=job_id,
            )
            log.info("agent_prompt", worker_id=worker_id, target_id=job["target_id"])
            try:
                result = await ch.prompt(prompt, timeout=config.AGENT_TIMEOUT)
            finally:
                await ch.close()
                await self.store.set_worker_status(worker_id, "dead")

        for u in result.usages:
            await self.store.record_usage(
                agent=spec.name, runtime=spec.runtime, model=spec.model,
                tokens_in=u.tokens_in, tokens_out=u.tokens_out,
                cache_read=u.cache_read, cache_write=u.cache_write,
                cost_usd=u.cost_usd, trace_id=job["trace_id"],
                saga_id=job["saga_id"], job_id=job_id,
            )

        if not result.success:
            log.warning("agent_error", stop_reason=result.stop_reason,
                        error=result.error_message)
            status = await self.store.fail_job(job_id)
            log.info("job_failed", new_status=status)
            return

        if not sagas.validate(stage, result.data):
            log.warning("schema_invalid", has_data=result.data is not None)
            status = await self.store.fail_job(job_id)  # re-arm; prompt strengthens on retry
            log.info("job_failed", new_status=status)
            return

        cost = sum((u.cost_usd or 0) for u in result.usages)
        log.info("agent_ok", turns=len(result.usages), cost_usd=round(cost, 6))
        await sagas.persist_and_advance(self.store, job, result.data)

    async def _drain_monitor(self) -> None:
        """--drain: stop once no onboarding job is ready/leased (queue emptied).
        Safe because finish_stage enqueues the next stage in the same transaction
        that completes the current one — there is no zero-work window mid-saga."""
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), 1.0)
                return
            except asyncio.TimeoutError:
                pass
            n = await self.store.pool.fetchval(
                "SELECT count(*) FROM jobs WHERE stage = ANY($1::text[]) "
                "AND status IN ('ready', 'leased')",
                sagas.ONBOARDING_STAGES,
            )
            if n == 0:
                log.info("drain_complete")
                self.request_stop()
                return

    async def run(self, *, drain: bool = False) -> None:
        await self.reconcile_on_boot()
        coros = [self._reclaim_loop(), self._schedule_loop()]
        if drain:
            coros.append(self._drain_monitor())
        await asyncio.gather(*coros)

    def request_stop(self) -> None:
        self._stop.set()


async def main() -> None:
    import sys
    drain = "--drain" in sys.argv
    telemetry.configure()
    store = await Store.connect()
    sup = Supervisor(store, boot_epoch=os.environ.get("BOOT_EPOCH") or uuid.uuid4().hex)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, sup.request_stop)

    log.info("supervisor_starting", boot_epoch=sup.boot_epoch, drain=drain)
    try:
        await sup.run(drain=drain)
    finally:
        await store.close()


if __name__ == "__main__":
    asyncio.run(main())
