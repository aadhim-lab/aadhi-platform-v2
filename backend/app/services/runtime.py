"""Agent Execution Runtime.

Executes one leased task: builds scoped context, calls the model gateway with the agent's
versioned system prompt, validates structured output, writes files to the isolated project
workspace, records costs/messages/artifacts and drives the build-review-correct loop.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..models import (
    Agent,
    AgentMessage,
    AgentSession,
    AgentVersion,
    Defect,
    Project,
    ProjectAcceptanceCriterion,
    ReleaseRecord,
    Repository,
    RepositoryConnection,
    SecurityFinding,
    Task,
    TaskDependency,
    TestRun,
    TestSuite,
    UsageRecord,
)
from ..security import decrypt_secret
from . import connections, gates, integrity, orchestrator, run_check, scanners, storage
from .github import GitHub, GitHubError
from .model_gateway import ModelError, ModelUnavailable, complete_json


class NonRetryable(RuntimeError):
    pass


def log(db: Session, task: Task, content: str, level: str = "info", kind: str = "log", session_id: str | None = None) -> None:
    db.add(AgentMessage(tenant_id=task.tenant_id, project_id=task.project_id, task_id=task.id, agent_id=task.agent_id,
                        session_id=session_id, level=level, kind=kind, content=audit.redact(content)[:20000]))
    db.commit()


# ------------------------------------------------------------------------------------------- context
def _deps(db: Session, task: Task) -> list[Task]:
    ids = db.scalars(select(TaskDependency.depends_on_id).where(TaskDependency.task_id == task.id)).all()
    return list(db.scalars(select(Task).where(Task.id.in_(ids)))) if ids else []


def _criteria(db: Session, project: Project) -> list[ProjectAcceptanceCriterion]:
    return list(db.scalars(select(ProjectAcceptanceCriterion).where(ProjectAcceptanceCriterion.project_id == project.id)
                           .order_by(ProjectAcceptanceCriterion.code)))


_IMPORT = re.compile(r"""(?:import|export|part)\s+['"]([^'"]+)['"]|require\(\s*['"]([^'"]+)['"]\s*\)|from\s+['"]([^'"]+)['"]""")


def imported_files(files: dict[str, str], paths: set[str]) -> set[str]:
    """Workspace files that the given files import: relative imports, and Dart package:<own name>/ imports."""
    out: set[str] = set()
    pubs = {str(PurePosixPath(p).parent): files[p] for p in files if p.endswith("pubspec.yaml")}
    for path in paths:
        src = files.get(path)
        if not src:
            continue
        base = PurePosixPath(path).parent
        for m in _IMPORT.finditer(src):
            ref = next(g for g in m.groups() if g)
            cands = []
            if ref.startswith("package:"):
                pkg, _, rel = ref[len("package:"):].partition("/")
                for app_dir, text in pubs.items():
                    if re.search(rf"^name:\s*{re.escape(pkg)}\s*$", text, re.M):
                        cands.append(str(PurePosixPath(app_dir) / "lib" / rel))
            elif ref.startswith("."):
                p = os.path.normpath(str(base / ref)).replace(os.sep, "/")
                cands += [p, p + ".js", p + ".ts", p + ".jsx", p + ".tsx", p + "/index.js"]
            out.update(c.lstrip("./") for c in cands if c.lstrip("./") in files or c in files)
    return out


def build_context(db: Session, project: Project, task: Task, include_files: bool, file_budget: int = 150_000,
                  focus: tuple[str, ...] = (), exclude: frozenset[str] = frozenset()) -> str:
    a = project.analysis or {}
    parts = [
        f"# Project: {project.name}\nType: {project.kind}\nExecution mode: {project.mode}",
        f"## Objective\n{a.get('objective') or project.objective}",
        "## Functional requirements\n" + "\n".join(f"- {x}" for x in a.get("functional", [])[:40]),
        "## Non-functional requirements\n" + "\n".join(f"- {x}" for x in a.get("non_functional", [])[:20]),
        "## Architecture\n" + json.dumps(a.get("architecture", {}), indent=1),
        "## Acceptance criteria\n" + "\n".join(f"- {c.code}: {c.text}" for c in _criteria(db, project)),
        "## Assumptions\n" + "\n".join(f"- {x['text'] if isinstance(x, dict) else x}" for x in a.get("assumptions", [])),
    ]
    if brief := connections.agent_brief(db, project.id):  # settings and variable names only, never secrets
        parts.append(brief)
    for d in _deps(db, task):
        out = d.output or {}
        parts.append(f"## Output of {d.key} — {d.title}\n{str(out.get('summary', ''))[:4000]}"
                     + (f"\nFiles: {', '.join(out.get('files', [])[:80])}" if out.get("files") else ""))
        if out.get("context_files"):
            for path, content in list(out["context_files"].items())[:40]:
                parts.append(f"### Existing file {path}\n```\n{content[:12000]}\n```")
    if include_files:
        used = 0
        s = get_settings()
        if s.local_models_enabled:
            file_budget = min(file_budget, s.local_file_budget_chars)
        files = {k: v for k, v in storage.read_workspace(project.tenant_id, project.id).items() if k not in exclude}
        # source code before documents and manifests, so a small context window is spent on the code
        files = dict(sorted(files.items(), key=lambda kv: (_is_secondary(kv[0]), kv[0])))
        if focus:  # files in the same part of the repository first (e.g. mobile/ for the mobile app)
            files = dict(sorted(files.items(), key=lambda kv: (not kv[0].startswith(focus), _is_secondary(kv[0]), kv[0])))
        flagged = {str(d.get("file") or "").lstrip("./") for d in task.input_context.get("defects", [])} - {""}
        if flagged:  # correction steps see the flagged files first, then the files they import (their APIs)
            related = imported_files(files, flagged) - flagged
            files = dict(sorted(files.items(), key=lambda kv: (kv[0].lstrip("./") not in flagged,
                                                                kv[0].lstrip("./") not in related, kv[0])))
        for path, content in files.items():
            if used + len(content) > file_budget:
                parts.append(f"(workspace truncated; {len(files)} files total)")
                break
            parts.append(f"### Workspace file {path}\n```\n{content}\n```")
            used += len(content)
    if task.input_context.get("defects"):
        parts.append("## Defects you must fix\n" + "\n".join(f"- [{d.get('severity')}] {d.get('file', '')}: {d.get('message')}"
                                                             for d in task.input_context["defects"]))
    return "\n\n".join(parts)


FILES_SCHEMA = ('Respond with JSON: {"summary": string, "files": [{"path": string, "content": string}], '
                '"assumptions": string[], "notes": string[]}. Paths are relative to the repository root. '
                'Return complete file contents (no placeholders, no ellipses). Never include secrets; use environment variables '
                'and a .env.example with placeholder values. To remove a file that is now wrong or duplicated, list '
                '{"path": string, "delete": true} instead of content.')
DOCS_SCHEMA = ('Respond with JSON: {"summary": string, "documents": [{"path": string, "content": string}], '
               '"decisions": [{"title": string, "decision": string, "consequences": string}]}. Documents are markdown under docs/ '
               'unless stated otherwise.')
REVIEW_SCHEMA = ('Respond with JSON: {"verdict": "approve" | "changes_requested", "summary": string, '
                 '"findings": [{"severity": "critical"|"high"|"medium"|"low", "file": string, "message": string, '
                 '"capability": string}]}. Request changes only for defects that violate acceptance criteria, correctness, '
                 'security or maintainability; list minor suggestions as low severity. You may see only part of the '
                 'workspace: judge only code you can see, name the file and the exact problem, and never report a file as '
                 'truncated or "needs verification". Something the requirement allows (an optional field, a feature it '
                 'rules out) is not a defect. Critical and high are for broken behaviour, security holes or data loss.')
QA_SCHEMA = ('Respond with JSON: {"summary": string, "files": [{"path": string, "content": string}], '
             '"criteria_map": [{"code": string, "test": string, "method": "automated"|"manual"}], '
             '"test_plan": string}. Put tests under tests/ (or the stack\'s conventional test folder).')


# ------------------------------------------------------------------------------------------- model call
# Which local model serves each kind of task. Review and security use a different model family from the
# developer so findings are independent.
ROLE_BY_KIND = {"develop": "code", "qa": "code", "review": "review", "security": "review"}

def call_agent(db: Session, project: Project, task: Task, prompt: str, max_tokens: int = 32000) -> dict:
    agent = db.get(Agent, task.agent_id) if task.agent_id else None
    version = None
    if agent:
        version = db.scalars(select(AgentVersion).where(AgentVersion.agent_id == agent.id, AgentVersion.is_current.is_(True))).first()
    system = version.system_prompt if version else "You are a senior software delivery agent. Respond only with JSON."
    sess = AgentSession(tenant_id=task.tenant_id, project_id=task.project_id, agent_id=task.agent_id or "", task_id=task.id,
                        attempt=task.attempts)
    if task.agent_id:
        db.add(sess)
        db.commit()
    log(db, task, f"{agent.name if agent else 'Agent'} started: {task.title} (attempt {task.attempts})",
        session_id=sess.id if task.agent_id else None)
    role = ROLE_BY_KIND.get(task.kind, "general")
    try:
        res = complete_json(db, task.tenant_id, system, prompt, role=role, max_tokens=max_tokens,
                            effort="high" if task.kind in ("develop", "review") else "medium")
    except ModelUnavailable as e:
        raise NonRetryable(str(e)) from e
    except ModelError as e:
        raise RuntimeError(str(e)) from e
    out = res.completion
    for skipped in res.attempts:
        log(db, task, f"Model attempt failed, trying next: {skipped}", level="warning", session_id=sess.id if task.agent_id else None)
    record_usage(db, project, task, out.model, out.tokens_in, out.tokens_out, out.cost_usd)
    if task.agent_id:
        sess.status, sess.model, sess.tokens_in, sess.tokens_out = "completed", out.model, out.tokens_in, out.tokens_out
        sess.cost_usd, sess.finished_at = out.cost_usd, datetime.now(timezone.utc)
    log(db, task, f"Model {out.model}: {out.tokens_in} in / {out.tokens_out} out tokens, ${out.cost_usd:.4f}, {out.latency_ms} ms",
        session_id=sess.id if task.agent_id else None)
    return res.data


def record_usage(db: Session, project: Project, task: Task | None, model: str, tin: int, tout: int, cost: float) -> None:
    db.add(UsageRecord(tenant_id=project.tenant_id, project_id=project.id, task_id=task.id if task else None,
                       kind="model_tokens", quantity=tin + tout, unit="tokens", cost_usd=cost,
                       meta={"model": model, "input": tin, "output": tout}))
    project.spent_usd = round(project.spent_usd + cost, 6)
    if task:
        task.cost_usd = round(task.cost_usd + cost, 6)
    db.commit()


def _is_secondary(path: str) -> bool:
    p = path.lower()
    return p.startswith(("docs/", "k8s/", "ci/", ".github/")) or p.endswith((".md", ".txt"))


def write_files(db: Session, project: Project, task: Task, files: list) -> list[str]:
    written = []
    for f in files or []:
        if isinstance(f, dict) and "path" in f and f.get("delete") is True:
            # Removing a file the team generated (a duplicate copy, an obsolete module). Never in an existing
            # customer system, where files are the customer's (governance: never overwrite customer data).
            if project.kind in ("enhancement", "defect"):
                log(db, task, f"Kept {f['path']}: files of an existing system are not deleted", "warn")
                continue
            try:
                rel = storage.safe_rel_path(str(f["path"]))
            except ValueError as e:
                log(db, task, f"Rejected file path: {e}", "warn")
                continue
            if storage.read_workspace_file(project.tenant_id, project.id, rel) is not None:
                storage.delete_workspace_file(project.tenant_id, project.id, rel)
                written.append(rel)
                log(db, task, f"Deleted {rel}", kind="output")
            continue
        if not isinstance(f, dict) or "path" not in f or "content" not in f:
            continue
        try:
            rel = storage.safe_rel_path(str(f["path"]))
        except ValueError as e:
            log(db, task, f"Rejected file path: {e}", "warn")
            continue
        content = str(f["content"])
        findings = scanners.secret_scan({rel: content})
        if any(x["severity"] == "critical" for x in findings):
            log(db, task, f"Blocked write of {rel}: contains a credential pattern", "error")
            continue
        storage.write_workspace_file(project.tenant_id, project.id, rel, content)
        written.append(rel)
    return written


# ------------------------------------------------------------------------------------------- handlers
def h_discovery(db: Session, project: Project, task: Task) -> dict:
    repo = db.get(Repository, project.repository_id) if project.repository_id else None
    if not repo:
        raise NonRetryable("No repository connected to this project")
    conn = db.get(RepositoryConnection, repo.connection_id)
    gh = GitHub(decrypt_secret(conn.token_enc))
    try:
        disc = gh.discover(repo.full_name)
    except GitHubError as e:
        if e.status in (401, 403, 404):
            raise NonRetryable(f"Repository access insufficient: {e}") from e
        raise
    repo.discovery = {k: v for k, v in disc.items() if k != "paths"} | {"path_sample": disc["paths"][:300]}
    repo.default_branch = disc["default_branch"]
    log(db, task, f"Discovered {disc['file_count']} files; stack: {', '.join(disc['stack']) or 'unknown'}; "
                  f"baseline {disc['baseline_sha'][:10]}")
    summary = (f"Repository {repo.full_name} @ {disc['default_branch']} ({disc['baseline_sha'][:10]}). "
               f"{disc['file_count']} files. Stack: {', '.join(disc['stack']) or 'unknown'}. "
               f"Languages: {', '.join(disc['languages'])}. CI: {len(disc['ci'])} workflow(s). Tests: {len(disc['tests'])} file(s). "
               f"Migrations: {len(disc['migrations'])} file(s).")
    doc = f"# Discovery report\n\n{summary}\n\n## README excerpt\n\n{disc['readme'][:3000]}\n"
    art = storage.store_bytes(db, project.tenant_id, project.id, "report", "discovery-report.md", doc.encode(), task.id)
    return {"summary": summary, "baseline_sha": disc["baseline_sha"], "paths": disc["paths"][:3000],
            "artifact_id": art.id, "stack": disc["stack"]}


def h_impact(db: Session, project: Project, task: Task) -> dict:
    disc = next((d.output for d in _deps(db, task) if d.key == "T-DISC"), {}) or {}
    repo = db.get(Repository, project.repository_id)
    conn = db.get(RepositoryConnection, repo.connection_id)
    gh = GitHub(decrypt_secret(conn.token_enc))
    req = project.objective or (project.analysis or {}).get("summary", "")
    pick = call_agent(db, project, task,
                      f"Requirement:\n{req}\n\nRepository files:\n" + "\n".join(disc.get("paths", [])[:2500])
                      + '\n\nSelect up to 30 existing files most relevant to implementing this change. '
                        'Respond with JSON {"paths": string[]}.', max_tokens=4000)
    context_files: dict[str, str] = {}
    for p in (pick.get("paths") or [])[:30]:
        if p in disc.get("paths", []):
            try:
                context_files[p] = gh.read_file(repo.full_name, p, disc.get("baseline_sha", repo.default_branch))[:40000]
            except GitHubError:
                pass
    files_txt = "\n\n".join(f"### {p}\n```\n{c[:15000]}\n```" for p, c in context_files.items())
    out = call_agent(db, project, task,
                     f"{build_context(db, project, task, False)}\n\n{files_txt}\n\nProduce a change impact analysis covering: "
                     "requested changes, affected functionality, modules to modify, modules that must remain untouched, "
                     "database, API compatibility, UX, security and migration impact, regression tests required and rollback approach. "
                     + DOCS_SCHEMA)
    written = write_files(db, project, task, out.get("documents", []))
    return {"summary": out.get("summary", ""), "files": written, "context_files": context_files,
            "baseline_sha": disc.get("baseline_sha", "")}


def h_documents(db: Session, project: Project, task: Task) -> dict:
    extra = ""
    if task.kind == "design" and task.capability == "ui_ux_design":
        extra = (" Also produce static, self-contained HTML wireframes (inline CSS, no external assets, no scripts) "
                 "for the key screens under docs/wireframes/<screen>.html.")
    if task.kind == "docs":
        extra = (" Include README.md at the repository root, docs/RUNBOOK.md (deploy, backup, restore, rollback, monitoring), "
                 "docs/USER_GUIDE.md and docs/ADMIN_GUIDE.md, docs/KNOWN_LIMITATIONS.md.")
    out = call_agent(db, project, task, f"{build_context(db, project, task, task.kind == 'docs', 80_000)}\n\n"
                                        f"Task {task.key}: {task.title}\nObjective: {task.objective}\n"
                                        f"Expected output: {task.expected_output}.{extra}\n\n{DOCS_SCHEMA}")
    written = write_files(db, project, task, out.get("documents", []))
    if task.kind == "design":
        from ..models import ArchitectureDecision

        n = len(db.scalars(select(ArchitectureDecision.id).where(ArchitectureDecision.project_id == project.id)).all())
        for d in out.get("decisions", [])[:10]:
            n += 1
            db.add(ArchitectureDecision(tenant_id=project.tenant_id, project_id=project.id, number=n,
                                        title=str(d.get("title", ""))[:300], decision=str(d.get("decision", "")),
                                        consequences=str(d.get("consequences", "")), status="proposed"))
        for w in [p for p in written if p.startswith("docs/wireframes/") and p.endswith(".html")]:
            orchestrator.enqueue_job(db, project.tenant_id, "capture", {"workspace_file": w, "phase": "design",
                                                                       "scenario": f"Wireframe {w.rsplit('/', 1)[-1]}"},
                                     project.id)
    return {"summary": out.get("summary", ""), "files": written}


def _split_large_correction(db: Session, project: Project, task: Task) -> None:
    """On local models, keep the first few findings on this corrective task and move the rest to sibling tasks
    that the same gate waits for, so each fix fits the local model's output budget."""
    s = get_settings()
    defects = task.input_context.get("defects") or []
    batch = s.local_fix_batch if s.local_models_enabled else 0
    if not (task.correction_of and batch and len(defects) > batch):
        return
    created = []
    for i in range(batch, len(defects), batch):
        items = defects[i:i + batch]
        n = len(db.scalars(select(Task.id).where(Task.project_id == project.id)).all())
        fix = Task(tenant_id=task.tenant_id, project_id=project.id, milestone_id=task.milestone_id,
                   key=f"T-FIX{n + 1:02d}", title=f"Correct {len(items)} finding(s) ({task.capability.replace('_', ' ')})",
                   kind=task.kind, capability=task.capability, agent_id=task.agent_id, objective=task.objective,
                   expected_output=task.expected_output, input_context={"defects": items}, status="ready",
                   correction_of=task.correction_of, position=task.position)
        db.add(fix)
        db.flush()
        for d in items:
            df = db.get(Defect, d["defect_id"]) if d.get("defect_id") else None
            if df:
                df.fix_task_id = fix.id
        db.add(TaskDependency(task_id=task.correction_of, depends_on_id=fix.id))
        created.append(fix.key)
    task.input_context = {**task.input_context, "defects": defects[:batch]}
    task.title = f"Correct {batch} finding(s) ({task.capability.replace('_', ' ')})"
    db.commit()
    log(db, task, f"Split {len(defects)} findings into smaller fixes for the local model: {', '.join(created)}", "info", "handoff")


STAGED_PLAN_SCHEMA = ('Respond with JSON: {{"summary": string, "files": [{{"path": string, "purpose": string}}], '
                      '"assumptions": string[]}}. Do not write any file contents yet. List every file your part needs '
                      'for a complete, production-ready implementation (at most {n}), dependencies first, each with a '
                      'one-line purpose naming the classes, functions, endpoints or screens it holds. List a file '
                      'that already exists in the workspace only if your part must change it. Paths are relative to '
                      'the repository root.')


def _staged_plan(out: dict, limit: int) -> list[dict]:
    plan, seen = [], set()
    for f in out.get("files") or []:
        if not isinstance(f, dict) or not f.get("path"):
            continue
        try:
            rel = storage.safe_rel_path(str(f["path"]))
        except ValueError:
            continue
        if rel not in seen:
            seen.add(rel)
            plan.append({"path": rel, "purpose": str(f.get("purpose", ""))[:300]})
    return plan[:limit]


def _staged_prompt(base: str, head: str, plan_text: str, done: list[str], batch: list[str], own: dict[str, str],
                   s) -> str:
    """One staged call: shared context, the plan, this step's own nearest earlier files (bounded) and the batch."""
    near = sorted(done, key=lambda p: (not any(p.rsplit("/", 1)[0] == b.rsplit("/", 1)[0] for b in batch), -done.index(p)))
    ctx, used = [], 0
    for path in near:
        content = own.get(path, "")
        if used + len(content) > s.local_staged_written_budget_chars:
            continue
        ctx.append(f"### Already written by this task: {path}\n```\n{content}\n```")
        used += len(content)
    rest = [p for p in done if not any(f"task: {p}\n" in c for c in ctx)]
    if rest:
        ctx.append("Also already written by this task (not shown): " + ", ".join(rest))
    for path in batch:  # a planned file written by an earlier step: show it, so it is changed, not replaced blind
        if path in own and path not in done:
            ctx.append(f"### Current content of {path} (written by an earlier step: update it and keep everything it "
                       f"already does)\n```\n{own[path][:s.local_staged_file_budget_chars]}\n```")
    return (f"{base}\n\n{head}\n\n## File plan for this task\n{plan_text}\n\n" + "\n\n".join(ctx)
            + f"\n\nWrite now only these files, complete and production-ready, consistent with the plan and the "
            f"files above: {', '.join(batch)}. Other files of the plan are written in later steps.\n\n{FILES_SCHEMA}")


def _develop_staged(db: Session, project: Project, task: Task, policy: str) -> dict:
    """Plan the task's files, then write them a few at a time. Progress is kept on the task, so a retry after a
    failure resumes with the files still missing instead of starting again."""
    s = get_settings()
    head = (f"Task {task.key}: {task.title}\nObjective: {task.objective}\nExpected output: {task.expected_output}\n"
            f"{policy}")
    state = dict(task.input_context.get("staged") or {})
    if not state.get("plan"):
        out = call_agent(db, project, task, f"{build_context(db, project, task, True)}\n\n{head}\n\n"
                         + STAGED_PLAN_SCHEMA.format(n=s.local_staged_max_files), max_tokens=4000)
        plan = _staged_plan(out, s.local_staged_max_files)
        if not plan:
            raise RuntimeError("Agent returned no file plan")
        state = {"plan": plan, "done": [], "summary": str(out.get("summary", "")),
                 "assumptions": out.get("assumptions", []) if isinstance(out.get("assumptions"), list) else []}
        task.input_context = {**task.input_context, "staged": state}
        db.commit()
        log(db, task, f"Planned {len(plan)} file(s): {', '.join(p['path'] for p in plan)}", kind="handoff")
    planned = [p["path"] for p in state["plan"]]
    focus = tuple(sorted({p.split("/", 1)[0] + "/" for p in planned if "/" in p}))
    # the shared part of the prompt stays identical between calls, so the local model can reuse its prompt cache
    base = build_context(db, project, task, True, file_budget=s.local_staged_file_budget_chars, focus=focus,
                         exclude=frozenset(planned))
    plan_text = "\n".join(f"- {p['path']}: {p['purpose']}" for p in state["plan"])
    notes: list = []
    k = max(1, s.local_staged_files_per_call)
    lean = None  # a smaller shared context, built only if one file on its own does not fit
    while remaining := [p for p in planned if p not in state["done"] and p not in state.get("skipped", [])]:
        own = storage.read_workspace(project.tenant_id, project.id)
        too_big = [p for p in remaining[:k] if p not in state["done"] and len(own.get(p, "")) > s.local_staged_max_rewrite_chars]
        if too_big:
            # rewriting a large existing file whole does not fit a local model's answer; keep it as it is
            state = {**state, "skipped": state.get("skipped", []) + too_big}
            task.input_context = {**task.input_context, "staged": state}
            db.commit()
            log(db, task, f"Left unchanged (too large for the local model to rewrite safely): {', '.join(too_big)}", "warning")
            continue
        batch = remaining[:k]
        try:
            out = call_agent(db, project, task, _staged_prompt(base, head, plan_text, state["done"], batch, own, s),
                             max_tokens=16000)
        except RuntimeError as e:
            if "ran out of output tokens" not in str(e):
                raise
            if len(batch) > 1:
                # the answer did not fit: write the first of these files on its own and carry on
                log(db, task, f"Answer for {len(batch)} files was too long; writing the rest of this step one file at a "
                    f"time", "warning")
                batch, k = batch[:1], 1
                prompt = _staged_prompt(base, head, plan_text, state["done"], batch, own, s)
            else:
                log(db, task, f"Answer for {batch[0]} was too long; retrying with a smaller context", "warning")
                lean = lean or build_context(db, project, task, False)
                prompt = _staged_prompt(lean, head, plan_text, [], batch, own, s)
            try:
                out = call_agent(db, project, task, prompt, max_tokens=16000)
            except RuntimeError as e2:
                if "ran out of output tokens" not in str(e2) or len(batch) > 1:
                    raise
                state = {**state, "skipped": state.get("skipped", []) + batch}
                task.input_context = {**task.input_context, "staged": state}
                db.commit()
                log(db, task, f"Skipped {batch[0]}: still too long for the local model; the review step checks what "
                    "is missing", "warning")
                continue
        answered = [f for f in out.get("files") or [] if isinstance(f, dict) and f.get("path")]
        written = write_files(db, project, task, answered)
        got = [p for p in batch if p in written]
        if not got:
            raise RuntimeError(f"Agent returned none of {', '.join(batch)}")
        state = {**state, "done": state["done"] + [p for p in written if p not in state["done"]]}
        if isinstance(out.get("notes"), list):
            notes += out["notes"]
        task.input_context = {**task.input_context, "staged": state}
        db.commit()
        log(db, task, f"Wrote {len(written)} file(s) ({len(state['done'])} of {len(planned)} planned): {', '.join(written)}",
            kind="output")
    if state.get("skipped"):
        notes.append(f"Not written by this step (too large for the local model): {', '.join(state['skipped'])}")
    return {"summary": state.get("summary", ""), "files": state["done"], "assumptions": state.get("assumptions", []),
            "notes": notes}


def h_develop(db: Session, project: Project, task: Task) -> dict:
    _split_large_correction(db, project, task)
    policy = ("This is an EXISTING system: make the smallest safe change, keep existing structure and public APIs, "
              "return full contents only for files you modify or add." if project.kind in ("enhancement", "defect") else
              "Produce a complete, runnable implementation of your part, consistent with files already in the workspace.")
    s = get_settings()
    if s.local_models_enabled and s.local_staged_develop and not task.correction_of and project.kind not in (
            "enhancement", "defect"):
        return _develop_staged(db, project, task, policy)
    out = call_agent(db, project, task,
                     f"{build_context(db, project, task, True)}\n\nTask {task.key}: {task.title}\nObjective: {task.objective}\n"
                     f"Expected output: {task.expected_output}\n{policy}\n\n{FILES_SCHEMA}", max_tokens=64000)
    written = write_files(db, project, task, out.get("files", []))
    if not written:
        raise RuntimeError("Agent returned no usable files")
    log(db, task, f"Wrote {len(written)} file(s): {', '.join(written[:15])}{' …' if len(written) > 15 else ''}", kind="output")
    # A correction for an integrity finding is checked straight away: an agent that says "fixed" while the same
    # problem is still there is told so, with the file as it is now, and tries again (at most twice).
    for attempt in range(2):
        left = _unfixed_integrity(project, task)
        if not left:
            break
        log(db, task, f"Still not fixed after the change ({len(left)}): {left[0][:200]}", "warn")
        files_now = storage.read_workspace(project.tenant_id, project.id)
        shown = "\n\n".join(f"--- {p} (current content) ---\n{files_now.get(p, '(missing)')[:12000]}"
                             for p in dict.fromkeys(_finding_files(left)))
        out = call_agent(db, project, task,
                         "Your previous change did NOT fix these findings; the checker still reports:\n- "
                         + "\n- ".join(left) + f"\n\n{shown}\n\nFix exactly these problems now. {FILES_SCHEMA}",
                         max_tokens=32000)
        more = write_files(db, project, task, out.get("files", []))
        written += [w for w in more if w not in written]
        log(db, task, f"Retry {attempt + 1}: wrote {len(more)} file(s)", kind="output")
    return {"summary": out.get("summary", ""), "files": written, "assumptions": out.get("assumptions", []),
            "notes": out.get("notes", [])}


def _defect_check(d: dict) -> str | None:
    m = re.match(r"\[(\w+)\] line \d+:", str(d.get("message", "")))
    return m.group(1) if m else None


def _unfixed_integrity(project: Project, task: Task) -> list[str]:
    """Integrity findings this correction task was given that the checker still reports for the same file."""
    wanted = {(c, d.get("file")) for d in (task.input_context or {}).get("defects", []) if (c := _defect_check(d))}
    if not wanted:
        return []
    now = integrity.run(storage.read_workspace(project.tenant_id, project.id))
    return [f"{f['file']}: [{f['check']}] line {f['line']}: {f['message']}" for f in now
            if (f["check"], f["file"]) in wanted]


def _finding_files(items: list[str]) -> list[str]:
    return [i.split(":", 1)[0] for i in items]


PATH_CAPABILITY = (("mobile/", "mobile_development"), ("web/", "frontend_development"),
                   ("frontend/", "frontend_development"), ("db/", "database_development"),
                   ("migrations/", "database_development"), ("k8s/", "devops"), ("docker", "devops"), ("ci/", "devops"),
                   (".github/", "devops"), ("src/integrations/", "third_party_integration"))


def _capability_for_path(path: str, available: set[str]) -> str | None:
    p = path.lstrip("./").lower()
    for prefix, cap in PATH_CAPABILITY:
        if (p.startswith(prefix) or f"/{prefix}" in p) and cap in available:
            return cap
    return None


def _correction(db: Session, project: Project, gate_task: Task, defects: list[dict], source: str) -> bool:
    """Create corrective tasks and re-queue the gate task. Returns False when the cycle limit is reached."""
    cycles = int(gate_task.input_context.get("cycles", 0))
    if cycles >= get_settings().max_correction_cycles:
        return False
    by_cap: dict[str, list[dict]] = {}
    develop = list(db.scalars(select(Task).where(Task.project_id == project.id, Task.kind == "develop",
                                                 Task.correction_of.is_(None))))
    develop_caps = {t.capability for t in develop}
    owner = {f: t.capability for t in develop for f in (t.output or {}).get("files", [])}
    for d in defects:
        cap = d.get("capability") if d.get("capability") in develop_caps else None
        # otherwise the specialist whose step wrote the flagged file fixes it (a mobile file goes to the mobile agent)
        cap = cap or owner.get(str(d.get("file") or "").lstrip("./")) or _capability_for_path(str(d.get("file") or ""),
                                                                                             develop_caps)
        by_cap.setdefault(cap or "backend_development", []).append(d)
    from .catalog import capability_to_agent_key

    cap_agent = capability_to_agent_key()
    agents = {a.key: a.id for a in db.scalars(select(Agent))}
    # Local models have a small output budget, so a long list of findings is split into several small fixes.
    batch = get_settings().local_fix_batch if get_settings().local_models_enabled else 0
    batches = [(cap, items[i:i + batch] if batch else items) for cap, items in by_cap.items()
               for i in range(0, len(items), batch or max(len(items), 1))]
    new_ids = []
    for cap, items in batches:
        n = len(db.scalars(select(Task.id).where(Task.project_id == project.id)).all())
        fix = Task(tenant_id=project.tenant_id, project_id=project.id, milestone_id=gate_task.milestone_id,
                   key=f"T-FIX{n + 1:02d}", title=f"Correct {len(items)} {source} finding(s) ({cap.replace('_', ' ')})",
                   kind="develop", capability=cap, agent_id=agents.get(cap_agent.get(cap, "backend")),
                   objective=f"Resolve the {source} findings listed below without changing unrelated behaviour.",
                   expected_output="Corrected files", input_context={"defects": items}, status="ready",
                   correction_of=gate_task.id, position=gate_task.position)
        db.add(fix)
        db.flush()
        for d in items:
            df = db.get(Defect, d["defect_id"]) if d.get("defect_id") else None
            if df:
                df.status, df.fix_task_id = "fixing", fix.id
        new_ids.append(fix.id)
        db.add(TaskDependency(task_id=gate_task.id, depends_on_id=fix.id))
    gate_task.input_context = {**gate_task.input_context, "cycles": cycles + 1}
    gate_task.status = "pending"
    gate_task.lease_until = None
    log(db, gate_task, f"Correction cycle {cycles + 1}: created {len(new_ids)} corrective task(s); {gate_task.key} will re-run.",
        "warn", "handoff")
    return True


_SPECULATIVE = re.compile(r"needs? (further |to be )?verif|could not (be )?verif|cannot verify|unable to verify|is truncated|"
                          r"file (was|is) truncated|not shown|may not be implemented|appears to be incomplete", re.I)


def h_review(db: Session, project: Project, task: Task) -> dict:
    out = call_agent(db, project, task, f"{build_context(db, project, task, True, 220_000)}\n\nYou are the independent reviewer. "
                                        f"Evaluate the workspace against the acceptance criteria.\n{REVIEW_SCHEMA}", max_tokens=16000)
    findings = [f for f in out.get("findings", []) if isinstance(f, dict)]
    for f in findings:
        # A guess about code the reviewer could not see is not a defect: it is kept as a note, not a release blocker.
        if f.get("severity") in ("critical", "high", "medium") and _SPECULATIVE.search(str(f.get("message", ""))):
            f["severity"] = "low"
            f["message"] = "Unverified: " + str(f.get("message", ""))
    flagged = {str(f.get("file") or "") for f in findings}
    stubs = [f for f in scanners.placeholder_scan(storage.read_workspace(project.tenant_id, project.id))
             if f["file"] not in flagged]
    if stubs:
        log(db, task, f"Placeholder check: {len(stubs)} file(s) simulate or stub required behaviour: "
                      f"{', '.join(f['file'] for f in stubs[:10])}", "warn")
        findings += stubs
    blocking = [f for f in findings if f.get("severity") in ("critical", "high")]
    verdict = "changes_requested" if stubs else out.get("verdict", "changes_requested" if blocking else "approve")
    defects = []
    for f in findings:
        if f.get("severity") in ("critical", "high", "medium"):
            d = Defect(tenant_id=project.tenant_id, project_id=project.id, title=str(f.get("message", ""))[:300],
                       description=f"{f.get('file', '')}: {f.get('message', '')}", severity=f.get("severity", "medium"),
                       release_blocking=f.get("severity") in ("critical", "high"), source_task_id=task.id)
            db.add(d)
            db.flush()
            defects.append({**f, "defect_id": d.id})
    if verdict == "changes_requested" and defects:
        if _correction(db, project, task, defects, "review"):
            return {"_requeue": True}
        log(db, task, "Correction limit reached; findings remain open for human decision.", "warn")
    return {"summary": out.get("summary", ""), "verdict": "approve" if not blocking else verdict, "findings": findings}


def h_qa(db: Session, project: Project, task: Task) -> dict:
    files_written: list[str] = []
    criteria_map: list = []
    plan = ""
    if not task.input_context.get("tests_written"):
        out = call_agent(db, project, task, f"{build_context(db, project, task, True, 180_000)}\n\nWrite automated tests mapped to "
                                            f"each acceptance criterion and a concise test plan.\n{QA_SCHEMA}", max_tokens=48000)
        files_written = write_files(db, project, task, out.get("files", []))
        criteria_map = out.get("criteria_map", [])
        plan = out.get("test_plan", "")
        task.input_context = {**task.input_context, "tests_written": True, "criteria_map": criteria_map}
    files = storage.read_workspace(project.tenant_id, project.id)
    fixed, notes = integrity.autofix(files)
    if fixed:
        for rel, content in fixed.items():
            storage.write_workspace_file(project.tenant_id, project.id, rel, content)
        files.update(fixed)
        log(db, task, f"Fixed automatically: {'; '.join(notes)}"[:900], "info", "output")
    report = scanners.static_checks(files, get_settings().sandbox_timeout_seconds)
    # App integrity: the server can start, the app's calls match its routes, sign-up arguments line up, release
    # builds get the real server address, and no sample data or broken email checks ship. Each finding fails QA.
    findings = integrity.run(files)
    report["integrity"] = findings
    for f in findings:
        if f["severity"] in ("critical", "high"):
            report["results"].append({"file": f["file"], "status": "failed", "check": f["check"],
                                      "detail": f"[{f['check']}] line {f['line']}: {f['message']}"})
            report["failed"] += 1
    if report["failed"] == 0 and get_settings().run_check_enabled:
        # Only code that passes the checks above is worth starting. A server that cannot install, start, sign up
        # or sign in fails QA here with the end of its log.
        rc = run_check.run(project, files)
        report["run_check"] = {k: v for k, v in rc.items() if k != "findings"}
        log(db, task, f"Run check: {rc['status'].replace('_', ' ')}. {rc['detail']}"[:900],
            "warn" if rc["status"] == "failed" else "info", "output")
        for f in rc["findings"]:
            report["results"].append({"file": f["file"], "status": "failed", "check": "runs", "detail": f["message"]})
            report["failed"] += 1
    suite = db.scalars(select(TestSuite).where(TestSuite.project_id == project.id, TestSuite.kind == "static")).first()
    if not suite:
        suite = TestSuite(tenant_id=project.tenant_id, project_id=project.id, name="Static validation", kind="static")
        db.add(suite)
        db.flush()
    run = TestRun(tenant_id=project.tenant_id, project_id=project.id, suite_id=suite.id, task_id=task.id,
                  status="passed" if report["failed"] == 0 else "failed", passed=report["passed"], failed=report["failed"],
                  skipped=report["skipped"], report=report)
    db.add(run)
    crit = {c.code: c for c in _criteria(db, project)}
    for m in task.input_context.get("criteria_map", []):
        c = crit.get(str(m.get("code")))
        if c:
            c.verification = f"{m.get('method', 'automated')}: {m.get('test', '')}"[:1000]
            c.status = "covered"
    log(db, task, f"Static validation: {report['passed']} passed, {report['failed']} failed, {report['skipped']} not executable offline",
        "info" if report["failed"] == 0 else "warn", "output")
    if report["failed"]:
        defects = []
        for r in [x for x in report["results"] if x["status"] == "failed"][:30]:
            label = {"server_files": "Server cannot start", "server_packages": "Server cannot install",
                     "api_contract": "App and server do not match", "argument_order": "Values passed in the wrong order",
                     "compile_time_env": "Release build loses its settings", "localhost": "App points at localhost",
                     "sample_data": "Sample data shown as real", "email_pattern": "Email check rejects real addresses",
                     "screen_share": "Screen share will close the app",
                     "runs": "Server does not run", "duplicate_server": "Two copies of the server"}.get(r.get("check", ""), "Check failed")
            d = Defect(tenant_id=project.tenant_id, project_id=project.id, title=f"{label}: {r['file']}"[:300],
                       description=r["detail"], severity="high", release_blocking=True, source_task_id=task.id)
            db.add(d)
            db.flush()
            defects.append({"severity": "high", "file": r["file"], "message": r["detail"], "defect_id": d.id})
        if len(defects) < report["failed"]:
            log(db, task, f"{report['failed'] - len(defects)} more finding(s) not listed; they come back on the next check",
                "warn", "output")
        if _correction(db, project, task, defects, "QA"):
            return {"_requeue": True}
    return {"summary": f"{plan[:1500]}\nStatic validation: {report['passed']} passed, {report['failed']} failed.",
            "files": files_written, "test_run_id": run.id}


RISKS_SCHEMA = ('Also include "risks": [{"severity": "critical"|"high"|"medium"|"low", "file": string, "message": string}] '
                'listing every concrete risk you found in the code (empty list only if there are none).')
_SERIOUS = re.compile(r"\b(critical|high[- ]risk|high[- ]severity|hard[- ]?coded (secret|credential|password|key)s?|"
                      r"sql injection|remote code execution|authentication bypass)\b", re.I)


def review_findings(threat: dict) -> list[dict]:
    """Turn the security reviewer's structured risks into findings. A summary that alleges serious risks without
    listing any is itself a high finding, so a vague review can never pass the security gate silently."""
    out = []
    for r in threat.get("risks") or []:
        if not isinstance(r, dict) or r.get("severity") not in ("critical", "high", "medium", "low"):
            continue
        msg = str(r.get("message", ""))[:500]
        out.append({"scanner": "threat-review", "rule": f"review:{msg[:100]}", "severity": r["severity"],
                    "file": str(r.get("file") or "")[:500], "line": 0, "message": msg})
    serious_listed = any(f["severity"] in ("critical", "high") for f in out)
    if not serious_listed and _alleges_serious_risk(str(threat.get("summary", ""))):
        out.append({"scanner": "threat-review", "rule": "review-reported-unlisted-risks", "severity": "high", "file": "",
                    "line": 0, "message": "The security review describes serious risks but lists none as findings: "
                                          + str(threat.get("summary", ""))[:300]})
    return out


def _alleges_serious_risk(summary: str) -> bool:
    for m in _SERIOUS.finditer(summary):
        before = summary[max(0, m.start() - 25):m.start()].lower()
        if not re.search(r"\b(no|not|without|zero|0|none of the)\b", before):
            return True
    return False


def h_security(db: Session, project: Project, task: Task) -> dict:
    files = storage.read_workspace(project.tenant_id, project.id)
    findings = scanners.secret_scan(files) + scanners.sast_scan(files) + scanners.dependency_review(files)
    threat = {}
    try:
        threat = call_agent(db, project, task, f"{build_context(db, project, task, True, 120_000)}\n\nWrite a concise threat model "
                                               f"(STRIDE) and security review as docs/SECURITY_REVIEW.md. {DOCS_SCHEMA} "
                                               f"{RISKS_SCHEMA}", 12000)
        write_files(db, project, task, threat.get("documents", []))
        findings += review_findings(threat)
    except NonRetryable as e:
        log(db, task, f"Threat model skipped: {e}", "warn")
    # resolve previous findings that no longer reproduce
    prev = db.scalars(select(SecurityFinding).where(SecurityFinding.project_id == project.id, SecurityFinding.status == "open")).all()
    current = {(f["rule"], f["file"], f["line"]) for f in findings}
    for p in prev:
        if (p.rule, p.file, p.line) not in current:
            p.status = "resolved"
    known = {(p.rule, p.file, p.line) for p in prev}
    for f in findings:
        if (f["rule"], f["file"], f["line"]) not in known:
            db.add(SecurityFinding(tenant_id=project.tenant_id, project_id=project.id, **f))
    blocking = [f for f in findings if f["severity"] in ("critical", "high")]
    log(db, task, f"Security scan: {len(findings)} finding(s), {len(blocking)} critical/high", "warn" if blocking else "info", "output")
    if blocking:
        defects = []
        for f in blocking[:30]:
            d = Defect(tenant_id=project.tenant_id, project_id=project.id, title=f"Security: {f['message']}",
                       description=f"{f['file']}:{f['line']} ({f['rule']})", severity=f["severity"], release_blocking=True,
                       source_task_id=task.id)
            db.add(d)
            db.flush()
            defects.append({**f, "defect_id": d.id})
        if _correction(db, project, task, defects, "security"):
            return {"_requeue": True}
    return {"summary": f"{len(findings)} finding(s); {len(blocking)} critical/high. {threat.get('summary', '')}"[:3000]}


def h_release(db: Session, project: Project, task: Task) -> dict:
    # resolve defects whose fix tasks completed and whose gate re-run passed
    for d in db.scalars(select(Defect).where(Defect.project_id == project.id, Defect.status == "fixing")):
        fix = db.get(Task, d.fix_task_id) if d.fix_task_id else None
        if fix and fix.status == "done":
            d.status = "resolved"
    db.flush()
    result = gates.evaluate(db, project)
    n = len(db.scalars(select(ReleaseRecord.id).where(ReleaseRecord.project_id == project.id)).all())
    version = f"1.0.{n}"
    manifest = json.dumps({"project": project.name, "version": version, "gates": result}, indent=2, default=str)
    pkg = storage.zip_workspace(project.tenant_id, project.id, {"RELEASE_MANIFEST.json": manifest})
    art = storage.store_bytes(db, project.tenant_id, project.id, "package",
                              f"{re.sub(r'[^a-z0-9]+', '-', project.name.lower()).strip('-')}-{version}.zip", pkg, task.id)
    rec = ReleaseRecord(tenant_id=project.tenant_id, project_id=project.id, version=version, gates=result,
                        passed=result["passed"], package_artifact_id=art.id,
                        notes="All mandatory gates passed." if result["passed"] else "Release blocked by failed gates.")
    db.add(rec)
    failed = [g["label"] for g in result["gates"] if g["status"] != "passed" and g["mandatory"]]
    log(db, task, ("Release gates passed." if result["passed"] else f"Release blocked: {', '.join(failed)}"),
        "info" if result["passed"] else "warn", "output")
    if project.repository_id:
        orchestrator.enqueue_job(db, project.tenant_id, "publish", {"release_id": rec.id}, project.id)
        log(db, task, "Queued publication to GitHub (feature branch + pull request).")
    return {"summary": rec.notes, "gates_passed": result["passed"], "release_id": rec.id, "package_artifact_id": art.id,
            "failed_gates": failed}


BUILD_MARK = "(flutter-analyze)"


def add_build_defects(db: Session, project: Project, errors: list[dict], run_url: str = "") -> bool:
    """Compile errors from a real mobile build become release-blocking defects owned by the QA gate. When the QA gate
    has not run yet in the current round, the fixes are created at once; otherwise Fix and re-check picks them up.
    Returns True when fix tasks were created."""
    qa = db.scalars(select(Task).where(Task.project_id == project.id, Task.kind == "qa",
                                       Task.correction_of.is_(None))).first()
    if not qa:
        return False
    for d in db.scalars(select(Defect).where(Defect.project_id == project.id, Defect.status == "open",
                                             Defect.description.like(f"%{BUILD_MARK}"))):
        d.status = "superseded"  # the newest build is the truth
    items = []
    for e in errors:
        d = Defect(tenant_id=project.tenant_id, project_id=project.id, title=f"Build error: {e['file']}:{e['line']}"[:300],
                   description=f"{e['message']} [{e.get('code', '')}] {BUILD_MARK}", severity="high",
                   release_blocking=True, source_task_id=qa.id)
        db.add(d)
        db.flush()
        items.append({"severity": "high", "file": e["file"], "message": f"line {e['line']}: {e['message']}",
                      "defect_id": d.id})
    if project.status == "running" and qa.status in ("pending", "ready"):
        return _correction(db, project, qa, items, "build")
    return False


def _open_build_items(db: Session, project: Project) -> list[dict]:
    out = []
    for d in db.scalars(select(Defect).where(Defect.project_id == project.id, Defect.status.in_(("open", "fixing")),
                                             Defect.description.like(f"%{BUILD_MARK}"))):
        f, _, line = d.title.removeprefix("Build error: ").rpartition(":")
        out.append({"severity": "high", "file": f, "message": f"line {line}: {d.description.replace(BUILD_MARK, '').strip()}",
                    "defect_id": d.id})
    return out


GATE_KINDS = ("review", "qa", "security")


def improve(db: Session, project: Project, user_id: str | None) -> dict:
    """Start another fix-and-re-check round after the release gates blocked a delivery.

    The open gate findings are superseded rather than resolved: every gate (review, QA, security) runs again on the
    current code with a fresh correction budget, re-raises whatever still fails, and sends it to the specialist who
    wrote the file. Documentation and the release gate then run again. Limited by max_improve_rounds."""
    if project.status != "release_blocked":
        raise ValueError("Only a project whose release was blocked can start an improvement round")
    tasks = list(db.scalars(select(Task).where(Task.project_id == project.id)))
    release = next((t for t in tasks if t.key == "T-RELEASE"), None)
    if not release:
        raise ValueError("This project has no release step")
    rounds = int((release.input_context or {}).get("improve_rounds", 0))
    limit = get_settings().max_improve_rounds
    if rounds >= limit:
        raise ValueError(f"The limit of {limit} improvement rounds is reached; review the open findings by hand")
    gates_ = [t for t in tasks if t.kind in GATE_KINDS and t.correction_of is None]
    gate_ids = {t.id for t in gates_}
    build_items = _open_build_items(db, project)
    build_ids = {i["defect_id"] for i in build_items}
    superseded = 0
    for d in db.scalars(select(Defect).where(Defect.project_id == project.id, Defect.status.in_(("open", "fixing")))):
        if d.source_task_id in gate_ids and d.id not in build_ids:
            d.status = "superseded"
            superseded += 1
    for t in gates_ + [x for x in tasks if x.kind == "docs" and x.correction_of is None]:
        t.input_context = {**(t.input_context or {}), "cycles": 0}
        t.status, t.attempts, t.error, t.lease_until = "pending", 0, "", None
    release.input_context = {**(release.input_context or {}), "improve_rounds": rounds + 1}
    release.status, release.attempts, release.error, release.lease_until = "pending", 0, "", None
    qa = next((t for t in gates_ if t.kind == "qa"), None)
    if qa and build_items:
        _correction(db, project, qa, build_items, "build")  # compile errors from the real build go straight to fixes
    project.status = "paused"
    orchestrator.start(db, project, user_id)
    log(db, release, f"Improvement round {rounds + 1} of {limit}: {superseded} open finding(s) will be re-checked; "
                     f"review, QA and security run again and send what still fails to the specialist who wrote it.",
        "info", "handoff")
    return {"round": rounds + 1, "limit": limit, "rechecked_findings": superseded, "build_errors": len(build_items)}


HANDLERS = {
    "discovery": h_discovery,
    "analyse": h_documents,
    "design": h_documents,
    "docs": h_documents,
    "develop": h_develop,
    "review": h_review,
    "qa": h_qa,
    "security": h_security,
    "release": h_release,
}


def execute(db: Session, task: Task) -> None:
    project = db.get(Project, task.project_id)
    handler = h_impact if task.key == "T-IMPACT" else HANDLERS.get(task.kind, h_documents)
    try:
        output = handler(db, project, task)
    except NonRetryable as e:
        db.rollback()
        task = db.get(Task, task.id)
        orchestrator.fail_task(db, task, str(e), retryable=False)
        log(db, task, f"Blocked: {e}", "error")
        db.commit()
        return
    except Exception as e:  # noqa: BLE001 - every failure is recorded and retried per policy
        db.rollback()
        task = db.get(Task, task.id)
        orchestrator.fail_task(db, task, f"{type(e).__name__}: {e}", retryable=True)
        log(db, task, f"Attempt {task.attempts} failed: {type(e).__name__}: {e}", "error")
        db.commit()
        return
    if output.get("_requeue"):
        orchestrator.refresh_ready(db, project)
        orchestrator.checkpoint(db, project, "task.correction", task)
        db.commit()
        return
    orchestrator.complete_task(db, task, output)
    log(db, task, f"Completed: {str(output.get('summary', ''))[:600]}", kind="output")
    audit.record(db, "task.completed", tenant_id=project.tenant_id, actor_label=f"agent:{task.capability}",
                 resource_type="task", resource_id=task.id, correlation_id=project.correlation_id,
                 data={"key": task.key, "cost_usd": task.cost_usd})
    db.commit()
