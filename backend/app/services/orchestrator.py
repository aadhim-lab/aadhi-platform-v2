"""Universal Orchestrator: durable task-graph execution on PostgreSQL.

State lives in the database, not in memory or model context: tasks are claimed with
``FOR UPDATE SKIP LOCKED`` leases, so a crashed worker's tasks are reclaimed when the lease
expires; every transition is checkpointed. Redis only carries wake-up signals.
"""
from __future__ import annotations

import os
import socket
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..models import (
    Approval,
    BackgroundJob,
    Project,
    Task,
    TaskDependency,
    WorkflowCheckpoint,
    WorkflowRun,
)

WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
ACTIVE_PROJECT_STATES = ("running",)
TERMINAL_TASK_STATES = ("done", "cancelled")


def now() -> datetime:
    return datetime.now(timezone.utc)


def signal(kind: str = "tasks") -> None:
    try:
        import redis

        redis.Redis.from_url(get_settings().redis_url, socket_timeout=2).lpush(f"asf:wake:{kind}", "1")
    except Exception:  # noqa: BLE001 - wake-ups are an optimisation; workers also poll
        pass


def current_run(db: Session, project_id: str) -> WorkflowRun | None:
    return db.scalars(select(WorkflowRun).where(WorkflowRun.project_id == project_id)
                      .order_by(WorkflowRun.created_at.desc())).first()


def checkpoint(db: Session, project: Project, event: str, task: Task | None = None, state: dict | None = None) -> None:
    run = current_run(db, project.id)
    if run:
        db.add(WorkflowCheckpoint(tenant_id=project.tenant_id, project_id=project.id, run_id=run.id,
                                  task_id=task.id if task else None, event=event, state=state or {}))


def refresh_ready(db: Session, project: Project) -> int:
    """Promote pending tasks whose dependencies are all done."""
    db.flush()
    pending = db.scalars(select(Task).where(Task.project_id == project.id, Task.status == "pending")).all()
    promoted = 0
    for t in pending:
        deps = db.scalars(select(Task.status).join(TaskDependency, TaskDependency.depends_on_id == Task.id)
                          .where(TaskDependency.task_id == t.id)).all()
        if all(s in TERMINAL_TASK_STATES for s in deps):
            t.status = "ready"
            promoted += 1
    return promoted


def update_progress(db: Session, project: Project) -> None:
    db.flush()
    rows = db.execute(select(Task.status, func.count()).where(Task.project_id == project.id).group_by(Task.status)).all()
    total = sum(c for _, c in rows) or 1
    done = sum(c for s, c in rows if s in TERMINAL_TASK_STATES)
    project.progress = round(done / total * 100, 1)


def start(db: Session, project: Project, user_id: str | None) -> WorkflowRun:
    if project.status not in ("approved", "paused", "blocked", "failed"):
        raise ValueError(f"Project cannot start from status '{project.status}'")
    pending_scope = db.scalars(select(Approval).where(Approval.project_id == project.id, Approval.status == "pending",
                                                      Approval.kind.in_(("scope", "budget")))).first()
    if pending_scope:
        raise ValueError("Resolve pending scope/budget approvals before starting execution")
    run = current_run(db, project.id)
    if not run or run.status in ("completed", "failed", "cancelled"):
        run = WorkflowRun(tenant_id=project.tenant_id, project_id=project.id, status="running", started_by=user_id)
        db.add(run)
        db.flush()
    run.status = "running"
    project.status = "running"
    # blocked/failed tasks get a fresh attempt budget on explicit resume
    db.execute(update(Task).where(Task.project_id == project.id, Task.status.in_(("blocked", "failed")))
               .values(status="pending", attempts=0, error=""))
    refresh_ready(db, project)
    checkpoint(db, project, "run.started")
    return run


def pause(db: Session, project: Project) -> None:
    project.status = "paused"
    run = current_run(db, project.id)
    if run:
        run.status = "paused"
    checkpoint(db, project, "run.paused")


def cancel(db: Session, project: Project) -> None:
    db.execute(update(Task).where(Task.project_id == project.id, Task.status.notin_(TERMINAL_TASK_STATES))
               .values(status="cancelled", lease_until=None))
    project.status = "cancelled"
    run = current_run(db, project.id)
    if run:
        run.status = "cancelled"
        run.finished_at = now()
    checkpoint(db, project, "run.cancelled")


def claim_next(db: Session) -> Task | None:
    """Atomically lease the next runnable task, honouring per-tenant concurrency quotas."""
    s = get_settings()
    t_now = now()
    # Reclaim expired leases (crashed workers)
    db.execute(update(Task).where(Task.status == "running", Task.lease_until < t_now)
               .values(status="ready", leased_by=None, error="Lease expired; task re-queued"))
    q = (select(Task).join(Project, Project.id == Task.project_id)
         .where(Task.status == "ready", Project.status.in_(ACTIVE_PROJECT_STATES))
         # longest-waiting ready task first, so one busy project cannot starve another; position breaks ties
         .order_by(Task.updated_at, Task.position).with_for_update(skip_locked=True, of=Task).limit(10))
    for task in db.scalars(q):
        project = db.get(Project, task.project_id)
        from ..models import Tenant

        tenant = db.get(Tenant, task.tenant_id)
        running = db.scalar(select(func.count()).select_from(Task)
                            .where(Task.tenant_id == task.tenant_id, Task.status == "running")) or 0
        if tenant and running >= tenant.max_concurrent_tasks:
            continue
        if project.spent_usd >= project.budget_usd:
            request_budget_approval(db, project)
            continue
        task.status = "running"
        task.attempts += 1
        task.leased_by = WORKER_ID
        task.lease_until = t_now + timedelta(seconds=s.task_lease_seconds)
        task.started_at = task.started_at or t_now
        checkpoint(db, project, "task.started", task, {"attempt": task.attempts})
        db.commit()
        return task
    db.commit()
    return None


def request_budget_approval(db: Session, project: Project) -> None:
    exists = db.scalars(select(Approval).where(Approval.project_id == project.id, Approval.kind == "budget",
                                               Approval.status == "pending")).first()
    project.status = "paused"
    if not exists:
        db.add(Approval(tenant_id=project.tenant_id, project_id=project.id, kind="budget", risk="medium",
                        title=f"Budget cap reached for {project.name}",
                        summary=f"Spent ${project.spent_usd:.2f} of ${project.budget_usd:.2f}. Approve an increase to continue.",
                        payload={"current_budget": project.budget_usd, "proposed_budget": round(project.budget_usd * 1.5, 2)},
                        requested_by="orchestrator"))
        audit.notify(db, project.tenant_id, "Budget approval required", f"{project.name} paused at its spending cap.",
                     link=f"/projects/{project.id}?tab=approvals", kind="approval")
    checkpoint(db, project, "run.paused.budget")


def complete_task(db: Session, task: Task, output: dict) -> None:
    project = db.get(Project, task.project_id)
    task.status = "done"
    task.output = output
    task.error = ""
    task.finished_at = now()
    task.lease_until = None
    checkpoint(db, project, "task.completed", task, {"summary": str(output.get("summary", ""))[:500]})
    refresh_ready(db, project)
    update_progress(db, project)
    finish_if_complete(db, project)


def fail_task(db: Session, task: Task, error: str, retryable: bool = True) -> None:
    project = db.get(Project, task.project_id)
    task.error = audit.redact(error)[:4000]
    task.lease_until = None
    if retryable and task.attempts < task.max_attempts:
        task.status = "ready"
        checkpoint(db, project, "task.retry", task, {"attempt": task.attempts, "error": task.error[:300]})
        return
    task.status = "blocked"
    task.finished_at = now()
    project.status = "blocked"
    run = current_run(db, project.id)
    if run:
        run.status = "paused"
        run.error = f"{task.key}: {task.error[:500]}"
    checkpoint(db, project, "task.blocked", task, {"error": task.error[:500]})
    audit.notify(db, project.tenant_id, f"Blocked: {task.title}", task.error[:500],
                 link=f"/projects/{project.id}?tab=execution", kind="blocker")


def finish_if_complete(db: Session, project: Project) -> None:
    db.flush()
    open_tasks = db.scalar(select(func.count()).select_from(Task).where(
        Task.project_id == project.id, Task.status.notin_(TERMINAL_TASK_STATES))) or 0
    if open_tasks:
        return
    run = current_run(db, project.id)
    if run:
        run.status = "completed"
        run.finished_at = now()
    if project.status == "running":
        release = db.scalars(select(Task).where(Task.project_id == project.id, Task.key == "T-RELEASE")).first()
        passed = bool(release and (release.output or {}).get("gates_passed"))
        project.status = "delivered" if passed else "release_blocked"
    checkpoint(db, project, "run.completed", state={"status": project.status})
    audit.notify(db, project.tenant_id, f"{project.name}: execution finished",
                 f"Status: {project.status.replace('_', ' ')}", link=f"/projects/{project.id}?tab=delivery", kind="success")


def enqueue_job(db: Session, tenant_id: str, kind: str, payload: dict, project_id: str | None = None,
                max_attempts: int = 3) -> BackgroundJob:
    job = BackgroundJob(tenant_id=tenant_id, project_id=project_id, kind=kind, payload=payload, max_attempts=max_attempts)
    db.add(job)
    db.flush()
    return job


def claim_job(db: Session) -> BackgroundJob | None:
    t_now = now()
    db.execute(update(BackgroundJob).where(BackgroundJob.status == "running", BackgroundJob.lease_until < t_now)
               .values(status="queued"))
    job = db.scalars(select(BackgroundJob).where(BackgroundJob.status == "queued", BackgroundJob.run_after <= t_now)
                     .order_by(BackgroundJob.created_at).with_for_update(skip_locked=True).limit(1)).first()
    if job:
        job.status = "running"
        job.attempts += 1
        job.lease_until = t_now + timedelta(minutes=10)
    db.commit()
    return job
