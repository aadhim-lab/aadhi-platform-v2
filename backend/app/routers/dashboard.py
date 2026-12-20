from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..api_utils import many, to_dict
from ..db import get_db
from ..deps import Principal, get_principal, require
from ..models import (
    AgentMessage,
    Approval,
    Deployment,
    Notification,
    Project,
    Task,
    UsageRecord,
)

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard")
def dashboard(p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    tid = p.tenant_id
    projects = db.scalars(select(Project).where(Project.tenant_id == tid)).all()
    by_status: dict[str, int] = {}
    for x in projects:
        by_status[x.status] = by_status.get(x.status, 0) + 1
    active = [x for x in projects if x.status in ("running", "paused", "blocked", "approved", "planned", "analysed")]
    done = db.scalar(select(func.count()).select_from(Task).where(Task.tenant_id == tid, Task.status == "done")) or 0
    finished = db.scalar(select(func.count()).select_from(Task).where(Task.tenant_id == tid,
                                                                      Task.status.in_(("done", "blocked")))) or 0
    durations = db.execute(select(Task.started_at, Task.finished_at).where(Task.tenant_id == tid, Task.status == "done",
                                                                           Task.started_at.is_not(None))).all()
    avg_min = round(sum((f - s).total_seconds() for s, f in durations if f and s) / 60 / len(durations), 1) if durations else None
    since = datetime.now(timezone.utc) - timedelta(days=30)
    spend = db.scalar(select(func.sum(UsageRecord.cost_usd)).where(UsageRecord.tenant_id == tid, UsageRecord.created_at >= since)) or 0
    week = []
    for i in range(6, -1, -1):
        day = (datetime.now(timezone.utc) - timedelta(days=i)).date()
        n = db.scalar(select(func.count()).select_from(Task).where(Task.tenant_id == tid, Task.status == "done",
                                                                   func.date(Task.finished_at) == day)) or 0
        week.append({"date": day.isoformat(), "completed": n})
    names = {x.id: x.name for x in projects}
    activity = db.scalars(select(AgentMessage).where(AgentMessage.tenant_id == tid).order_by(AgentMessage.created_at.desc()).limit(12)).all()
    deployments = db.scalars(select(Deployment).where(Deployment.tenant_id == tid).order_by(Deployment.created_at.desc()).limit(5)).all()
    pending = db.scalar(select(func.count()).select_from(Approval).where(Approval.tenant_id == tid, Approval.status == "pending")) or 0
    return {
        "kpis": {
            "active_projects": len(active),
            "total_projects": len(projects),
            "task_success_rate": round(done / finished * 100, 1) if finished else None,
            "avg_task_minutes": avg_min,
            "spend_30d_usd": round(spend, 2),
            "pending_approvals": pending,
        },
        "by_status": by_status,
        "throughput": week,
        "progress": [{"id": x.id, "name": x.name, "progress": x.progress, "status": x.status} for x in active[:8]],
        "activity": [to_dict(m, extra={"project_name": names.get(m.project_id)}) for m in activity],
        "deployments": [to_dict(d, extra={"project_name": names.get(d.project_id)}) for d in deployments],
    }


@router.get("/notifications")
def notifications(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.scalars(select(Notification).where(Notification.tenant_id == p.tenant_id,
                                                 (Notification.user_id.is_(None)) | (Notification.user_id == p.user.id))
                      .order_by(Notification.created_at.desc()).limit(50)).all()
    return {"items": many(rows), "unread": sum(1 for n in rows if n.read_at is None)}


@router.post("/notifications/read")
def mark_read(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    for n in db.scalars(select(Notification).where(Notification.tenant_id == p.tenant_id, Notification.read_at.is_(None))):
        n.read_at = now
    db.commit()
    return {"ok": True}
