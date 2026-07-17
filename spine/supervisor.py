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

from . import config, telemetry
from .store import Store

log = telemetry.get_logger("supervisor")


class Supervisor:
    def __init__(self, store: Store, *, boot_epoch: str | None = None,
                 reclaim_interval: float = 3.0):
        self.store = store
        self.boot_epoch = boot_epoch or uuid.uuid4().hex
        self.reclaim_interval = reclaim_interval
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
        """Skeleton scheduler: lease ready jobs and hand to dispatch. Dispatch is
        a no-op stub in Phase 0 (agent pools wired in Phase 1/2)."""
        conn = await self.store.listen(lambda payload: None)  # LISTEN/NOTIFY wake-ups
        try:
            while not self._stop.is_set():
                job = await self.store.acquire_job(
                    worker_id=f"sup:{self.boot_epoch}",
                    stages=["enrich", "extract", "link", "filter",
                            "match", "draft", "verify"],
                )
                if job is None:
                    await asyncio.sleep(0.5)
                    continue
                await self._dispatch(job)
        finally:
            await self.store.pool.release(conn)

    async def _dispatch(self, job) -> None:
        # Phase 0 stub: real dispatch (pool select → RPC prompt → persist artifact
        # + event) lands with the sagas in Phase 1/2. Release the lease immediately.
        telemetry.bind(job_id=job["id"], saga_id=job["saga_id"], trace_id=job["trace_id"])
        log.info("dispatch_stub", stage=job["stage"], target_id=job["target_id"])
        await self.store.fail_job(job["id"])  # re-arm; not implemented yet
        telemetry.clear()

    async def run(self) -> None:
        await self.reconcile_on_boot()
        await asyncio.gather(self._reclaim_loop(), self._schedule_loop())

    def request_stop(self) -> None:
        self._stop.set()


async def main() -> None:
    telemetry.configure()
    store = await Store.connect()
    sup = Supervisor(store, boot_epoch=os.environ.get("BOOT_EPOCH") or uuid.uuid4().hex)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, sup.request_stop)

    log.info("supervisor_starting", boot_epoch=sup.boot_epoch)
    try:
        await sup.run()
    finally:
        await store.close()


if __name__ == "__main__":
    asyncio.run(main())
