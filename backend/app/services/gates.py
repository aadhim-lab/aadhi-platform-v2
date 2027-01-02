"""Production release gates. A failed mandatory gate blocks release and explains why."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Approval, Defect, Project, SecurityFinding, Task, TestRun
from .storage import read_workspace


def evaluate(db: Session, project: Project, for_production: bool = False) -> dict:
    pid = project.id
    gates: list[dict] = []

    def gate(key: str, label: str, passed: bool | None, detail: str, mandatory: bool = True) -> None:
        gates.append({"key": key, "label": label, "status": "passed" if passed else ("pending" if passed is None else "failed"),
                      "detail": detail, "mandatory": mandatory})

    scope = db.scalars(select(Approval).where(Approval.project_id == pid, Approval.kind == "scope")
                       .order_by(Approval.created_at.desc())).first()
    gate("requirements", "Approved requirements", bool(scope and scope.status == "approved"),
         "Scope approved" if scope and scope.status == "approved" else "Scope approval missing")

    dev = db.scalars(select(Task).where(Task.project_id == pid, Task.kind == "develop")).all()
    dev_done = [t for t in dev if t.status == "done"]
    gate("build", "Implementation complete", bool(dev) and len(dev_done) == len(dev),
         f"{len(dev_done)}/{len(dev)} implementation tasks complete")

    run = db.scalars(select(TestRun).where(TestRun.project_id == pid).order_by(TestRun.created_at.desc())).first()
    gate("tests", "Required checks passing", bool(run and run.failed == 0 and run.passed > 0),
         f"Latest run: {run.passed} passed, {run.failed} failed, {run.skipped} not executable offline" if run else "No test run recorded")

    blocking = db.scalar(select(func.count()).select_from(Defect).where(
        Defect.project_id == pid, Defect.release_blocking.is_(True), Defect.status.in_(("open", "fixing")))) or 0
    gate("defects", "No release-blocking defects", blocking == 0, f"{blocking} release-blocking defect(s) open")

    sec = db.scalar(select(func.count()).select_from(SecurityFinding).where(
        SecurityFinding.project_id == pid, SecurityFinding.status == "open",
        SecurityFinding.severity.in_(("critical", "high")))) or 0
    sec_task = db.scalars(select(Task).where(Task.project_id == pid, Task.kind == "security")).first()
    gate("security", "Security policy satisfied", (sec == 0) if sec_task and sec_task.status == "done" else
         (False if sec else None), f"{sec} open critical/high finding(s)")

    review = db.scalars(select(Task).where(Task.project_id == pid, Task.kind == "review")).first()
    gate("review", "Independent review approved", bool(review and review.status == "done"
                                                       and (review.output or {}).get("verdict") == "approve"),
         f"Review verdict: {(review.output or {}).get('verdict', 'n/a') if review else 'n/a'}")

    files = read_workspace(project.tenant_id, pid)
    has_env = any(p.endswith(".env.example") for p in files)
    has_deploy = any(p.lower().endswith(("dockerfile", "docker-compose.yml", "compose.yml", ".yaml")) and
                     ("docker" in p.lower() or "compose" in p.lower() or "k8s" in p.lower()) for p in files)
    gate("configuration", "Configuration validated", has_env and has_deploy,
         ("Environment template present" if has_env else "Missing .env.example") + "; "
         + ("deployment manifests present" if has_deploy else "missing deployment manifests"))

    joined = "\n".join(v.lower() for k, v in files.items() if k.lower().endswith(".md"))
    gate("rollback", "Backup and rollback plan", "rollback" in joined and "backup" in joined,
         "Runbook covers backup and rollback" if "rollback" in joined else "No rollback procedure documented")

    migrations = [p for p in files if "migration" in p.lower()]
    gate("migrations", "Database migrations reviewed", (bool(review and review.status == "done")) if migrations else True,
         f"{len(migrations)} migration file(s)" if migrations else "No migrations in this change", mandatory=bool(migrations))

    if for_production:
        deploy_ok = db.scalars(select(Approval).where(Approval.project_id == pid, Approval.kind == "deployment",
                                                      Approval.status == "approved")).first()
        gate("customer_approval", "Customer deployment approval", bool(deploy_ok),
             "Approved" if deploy_ok else "Awaiting deployment approval")

    passed = all(g["status"] == "passed" for g in gates if g["mandatory"])
    return {"passed": passed, "gates": gates}
