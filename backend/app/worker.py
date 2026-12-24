"""ASF execution worker.

Run with ``python -m app.worker``. Any number of workers can run; leases in PostgreSQL guarantee
a task is executed by one worker at a time and is recovered if a worker dies.
"""
from __future__ import annotations

import logging
import signal
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import update

from .config import get_settings
from .db import SessionLocal
from .logging_setup import configure_logging
from .models import BackgroundJob, Task
from .services import jobs, orchestrator, runtime

log = logging.getLogger("asf.worker")
_stop = threading.Event()


def _heartbeat(task_id: str, done: threading.Event) -> None:
    lease = get_settings().task_lease_seconds
    while not done.wait(60):
        with SessionLocal() as db:
            db.execute(update(Task).where(Task.id == task_id, Task.status == "running")
                       .values(lease_until=datetime.now(timezone.utc) + timedelta(seconds=lease)))
            db.commit()


def _job_heartbeat(job_id: str, done: threading.Event) -> None:
    while not done.wait(60):
        with SessionLocal() as db:
            db.execute(update(BackgroundJob).where(BackgroundJob.id == job_id, BackgroundJob.status == "running")
                       .values(lease_until=datetime.now(timezone.utc) + timedelta(minutes=10)))
            db.commit()


def roles() -> set[str]:
    """What this worker runs: agent "tasks", background "jobs" (publish, screenshots, mobile builds), or both.
    Separate services can run each role on their own servers and scale independently."""
    r = {x.strip() for x in get_settings().worker_roles.split(",") if x.strip()}
    return (r & {"tasks", "jobs"}) or {"tasks", "jobs"}


def run_once(only: set[str] | None = None) -> bool:
    """Process at most one task and one job. Returns True if anything ran."""
    did = False
    only = only or {"tasks", "jobs"}
    with SessionLocal() as db:
        task = orchestrator.claim_next(db) if "tasks" in only else None
        if task:
            did = True
            log.info("task.start", extra={"task": task.key, "project": task.project_id})
            done = threading.Event()
            hb = threading.Thread(target=_heartbeat, args=(task.id, done), daemon=True)
            hb.start()
            try:
                runtime.execute(db, task)
            finally:
                done.set()
            log.info("task.end", extra={"task": task.key})
    with SessionLocal() as db:
        job = orchestrator.claim_job(db) if "jobs" in only else None
        if job:
            did = True
            log.info("job.start", extra={"job": job.kind, "id": job.id})
            done = threading.Event()
            threading.Thread(target=_job_heartbeat, args=(job.id, done), daemon=True).start()
            try:
                jobs.run(db, job)
            finally:
                done.set()
    return did


def check_models() -> None:
    """Log whether each platform model provider answers (never logs keys)."""
    from .services import model_gateway as mg

    s = get_settings()
    cfgs = mg.platform_fallbacks()
    if s.model_provider and s.model_provider != "none":
        cfgs.insert(0, mg.ProviderConfig(s.model_provider, s.model_name or mg.DEFAULT_MODELS.get(s.model_provider, ""),
                                         s.model_api_key, s.model_base_url, "platform"))
    log.info("model.local", extra=mg.local_status())
    for c in cfgs:
        try:
            out = mg.test_provider(c)
            log.info("model.check", extra={"provider": c.provider, "model": c.model, "ok": True, "latency_ms": out.latency_ms})
        except Exception as e:  # noqa: BLE001
            log.warning("model.check", extra={"provider": c.provider, "model": c.model, "ok": False, "error": str(e)[:200]})


def main() -> None:
    configure_logging()
    if "tasks" in roles():
        threading.Thread(target=check_models, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: _stop.set())
    signal.signal(signal.SIGINT, lambda *_: _stop.set())
    mine = roles()
    log.info("worker.started", extra={"worker": orchestrator.WORKER_ID, "roles": sorted(mine)})
    r = None
    try:
        import redis

        r = redis.Redis.from_url(get_settings().redis_url, socket_timeout=10)
    except Exception:  # noqa: BLE001
        r = None
    while not _stop.is_set():
        try:
            if run_once(mine):
                continue
            if r is not None:
                try:
                    r.blpop([f"asf:wake:{x}" for x in sorted(mine)], timeout=5)
                    continue
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(5)
        except Exception:  # noqa: BLE001 - never let the loop die; state is durable in the DB
            log.exception("worker.loop_error")
            time.sleep(5)
    log.info("worker.stopped")


if __name__ == "__main__":
    main()
