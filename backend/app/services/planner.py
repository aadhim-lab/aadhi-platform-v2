"""Planning and dynamic team formation.

Turns an approved analysis into milestones, a dependency-aware task graph and the smallest team
of agents that covers the required capabilities.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import (
    Agent,
    AgentAssignment,
    ArchitectureDecision,
    Milestone,
    Project,
    ProjectAcceptanceCriterion,
    ProjectAssumption,
    ProjectPlan,
    Task,
    TaskDependency,
)
from .catalog import capability_to_agent_key
from .model_gateway import PRICING


@dataclass
class TaskSpec:
    key: str
    title: str
    kind: str
    capability: str
    milestone: str
    objective: str
    expected_output: str
    deps: list[str] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)
    permissions: list[str] = field(default_factory=lambda: ["workspace:write"])
    budget: float = 1.5


MILESTONES = ["Discovery & Analysis", "Architecture & Design", "Build", "Quality & Security", "Release & Handover"]


def build_task_specs(project: Project, analysis: dict) -> list[TaskSpec]:
    caps = set(analysis.get("required_capabilities", []))
    kind = project.kind
    specs: list[TaskSpec] = []
    has_repo = bool(project.repository_id)

    def add(*a, **kw) -> TaskSpec:
        s = TaskSpec(*a, **kw)
        specs.append(s)
        return s

    first: list[str] = []
    if kind in ("enhancement", "defect") and has_repo:
        add("T-DISC", "Inspect existing repository and capture baseline", "discovery", "solution_architecture", MILESTONES[0],
            "Inspect structure, stack, APIs, schema, auth, tests and CI. Record the baseline commit and known constraints.",
            "Discovery report with stack inventory and baseline reference", permissions=["repo:read"])
        add("T-IMPACT", "Change impact analysis", "analyse", "solution_architecture", MILESTONES[0],
            "Identify affected and untouched modules, API/schema compatibility, migration, security and rollback impact.",
            "Impact analysis report", deps=["T-DISC"], permissions=["repo:read"])
        first = ["T-IMPACT"]
    add("T-REQ", "Requirements specification & traceability matrix", "analyse", "requirement_analysis", MILESTONES[0],
        "Produce the requirements specification, personas, acceptance criteria and traceability matrix.",
        "Requirements specification (markdown)", deps=first)
    add("T-ARCH", "Solution architecture & decision records", "design", "solution_architecture", MILESTONES[1],
        "Design the architecture, data model, API surface and deployment topology. Record ADRs.",
        "Architecture document, ADRs and diagrams", deps=["T-REQ"])
    ui = bool(caps & {"frontend_development", "ui_ux_design", "mobile_development"})
    if ui and kind != "defect":
        add("T-UX", "User journeys, wireframes & design system", "design", "ui_ux_design", MILESTONES[1],
            "Define user journeys, key screens and a design system. Produce static HTML wireframes.",
            "Design document and HTML wireframes", deps=["T-REQ"])

    build_keys: list[str] = []
    if kind == "defect":
        add("T-REPRO", "Reproduce and diagnose defect", "analyse", "qa_engineering", MILESTONES[2],
            "Reproduce the reported failure, analyse logs and code and identify root cause.",
            "Root-cause analysis", deps=["T-ARCH"])
        add("T-FIX", "Implement minimal safe fix", "develop", "backend_development", MILESTONES[2],
            "Implement the smallest change that fixes the root cause without altering unrelated behaviour.",
            "Code change and regression test", deps=["T-REPRO"])
        build_keys = ["T-FIX"]
    else:
        if caps & {"database_development", "backend_development"}:
            add("T-DB", "Database schema & migrations", "develop", "database_development", MILESTONES[2],
                "Implement the schema as versioned SQL migrations under server/migrations/ (the server lives in "
                "server/) with constraints and indexes, and the data access layer under server/src/. Seed only "
                "reference data the app needs (for example lookup values); never sample people, accounts or records.",
                "Migration files and data access layer", deps=["T-ARCH"])
            build_keys.append("T-DB")
        add("T-API", "Backend services & APIs", "develop", "backend_development", MILESTONES[2],
            "Implement domain services, authentication/authorisation and versioned REST APIs with validation, as ONE "
            "runnable server under server/: server/package.json (Node 20, Express, every package the code requires "
            "listed in dependencies, and a \"start\" script that runs the entry file) or server/requirements.txt "
            "with a FastAPI app, a /health route, configuration only from environment variables (PORT, DATABASE_URL, "
            "JWT_SECRET; documented in server/.env.example), and every file you import actually written. Put each "
            "route the clients call under /api (for example POST /api/auth/register, POST /api/auth/login, GET "
            "/api/<items>) and keep the OpenAPI contract identical to the routes. Sign-up accepts email, password and "
            "name fields by name, validates email with a simple pattern such as ^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$, "
            "and hashes passwords. Never seed or return sample people or records; an empty list is the honest answer.",
            "Backend source code and OpenAPI contract", deps=[k for k in ("T-ARCH", "T-DB") if k in {s.key for s in specs}])
        build_keys.append("T-API")
        if "frontend_development" in caps or ("ui_ux_design" in caps and "mobile_development" not in caps):
            if "mobile_development" in caps:
                add("T-WEB", "Admin web app & public website", "develop", "frontend_development", MILESTONES[2],
                    "Implement, against the API contract and design system: (1) the admin web app the business uses "
                    "to manage everything the mobile app creates (role-based login, dashboards, list/search/filter, "
                    "record detail and edit, review and correction queues, sync status with any connected external "
                    "system and a re-sync action, user management, CSV export, audit trail); and (2) the public "
                    "website that explains the product and links to the mobile app with Google Play and App Store "
                    "badges read from STORE_ANDROID_URL and STORE_IOS_URL (hide a badge whose URL is not set; show "
                    "'coming soon' when neither is). Put them under web/ (admin at /admin, public site at /).",
                    "Admin web app and public website source code",
                    deps=[k for k in ("T-UX", "T-API") if k in {s.key for s in specs}])
            else:
                add("T-WEB", "Frontend application", "develop", "frontend_development", MILESTONES[2],
                    "Implement the user interface against the API contract following the design system.",
                    "Frontend source code", deps=[k for k in ("T-UX", "T-API") if k in {s.key for s in specs}])
            build_keys.append("T-WEB")
        if "mobile_development" in caps:
            add("T-MOB", "Mobile application", "develop", "mobile_development", MILESTONES[2],
                "Implement the mobile app in Flutter (Dart, null-safe, Material 3) for Android and iPhone under mobile/: "
                "mobile/pubspec.yaml (name in snake_case, current stable packages), mobile/lib/ (screens, state, an "
                "API client that reads the backend URL from `const String.fromEnvironment('API_BASE_URL')` (it must be "
                "const, or release builds lose it) and calls exactly the server's /api routes, secure token "
                "storage, offline-friendly error states) and mobile/test/ widget and unit tests. Use image_picker for "
                "camera capture and compress photos before upload. Do not write the android/ or ios/ folders: the "
                "platform's build adds them; instead declare any extra Android permissions, services, receivers or "
                "main-activity intent filters in mobile/platform/android_manifest_additions.xml (a <manifest> with "
                "<uses-permission>, <application> and <main-activity> children) and extra iOS Info.plist keys in "
                "mobile/platform/ios_info_plist.json; INTERNET and the permissions of common packages (camera, "
                "microphone, notifications, location) are added automatically. Follow Google Play policy: never "
                "request READ_SMS, RECEIVE_SMS, READ_CALL_LOG or QUERY_ALL_PACKAGES (Play only allows them for default "
                "SMS, phone or assistant apps and the build removes them); to work with the user's messages, accept "
                "text shared from other apps through an ACTION_SEND text/plain intent filter and, only if the "
                "requirement needs it, a NotificationListenerService the user switches on themselves after a "
                "prominent in-app disclosure, processing message text for the stated purpose only. Schedule reminders "
                "with flutter_local_notifications using inexact alarms unless exact timing is essential, and ask for "
                "POST_NOTIFICATIONS at the moment it is needed. Call service methods with named arguments (for "
                "example signup(email: ..., password: ..., firstName: ...)) so values can never be swapped. Show only "
                "data loaded from the server (an empty state when there is none), never sample meetings or people. "
                "For Android screen sharing add flutter_background and, before starting the share, call "
                "Helper.requestCapturePermission() and FlutterBackground.enableBackgroundExecution() (the platform "
                "adds the media-projection service). Never put secrets in the app; it only talks to the backend.",
                "Flutter mobile app source code",
                deps=[k for k in ("T-UX", "T-API") if k in {s.key for s in specs}])
            build_keys.append("T-MOB")
        if "ai_engineering" in caps:
            add("T-AI", "AI features", "develop", "ai_engineering", MILESTONES[2],
                "Implement AI capabilities through a provider-neutral model interface with cost limits.",
                "AI module source code", deps=["T-API"])
            build_keys.append("T-AI")
        if "payment_integration" in caps:
            add("T-PAY", "Payment integration", "develop", "payment_integration", MILESTONES[2],
                "Integrate the payment provider using hosted checkout / tokenisation; never store card data.",
                "Payment integration code", deps=["T-API"], permissions=["workspace:write", "integration:sandbox"])
            build_keys.append("T-PAY")
        if "third_party_integration" in caps:
            add("T-INT", "Third-party integrations", "develop", "third_party_integration", MILESTONES[2],
                "Implement required third-party integrations and external systems behind adapters with retries, "
                "timeouts and an outbox so every record is eventually synced; follow the 'Customer systems' guidance "
                "in the context when present, read all credentials from environment variables, and expose sync status "
                "to the admin web app.",
                "Integration adapters", deps=["T-API"])
            build_keys.append("T-INT")

    add("T-REVIEW", "Independent code review", "review", "code_review", MILESTONES[3],
        "Review every implementation against acceptance criteria, maintainability and security.",
        "Review verdict and findings", deps=build_keys, permissions=["workspace:read"])
    add("T-QA", "Test plan, automated tests & execution", "qa", "qa_engineering", MILESTONES[3],
        "Write automated tests mapped to acceptance criteria and run the available checks.",
        "Test suite and test report", deps=["T-REVIEW"])
    add("T-SEC", "Security validation", "security", "security_engineering", MILESTONES[3],
        "Run secret scanning and static analysis; threat-model the solution.", "Security findings report",
        deps=["T-REVIEW"], permissions=["workspace:read"])
    add("T-OPS", "Containerisation, CI/CD & deployment manifests", "develop", "devops", MILESTONES[4],
        "Produce Dockerfiles, compose/Kubernetes manifests, CI pipeline, health checks and environment template. "
        "The server lives in server/ (put its Dockerfile there); do not create a second copy of the server. Secrets "
        "are never written as values: compose uses ${VAR:?VAR is required} from an untracked .env, Kubernetes uses a "
        "Secret created outside the repository (only non-secret settings in a ConfigMap), and CI generates throwaway "
        "values for its test database or reads the CI secret store. "
        "Mobile app builds are handled by the platform's own .github/workflows/asf-mobile.yml; do not write that file.",
        "Deployment manifests", deps=build_keys)
    add("T-DOCS", "Documentation & handover", "docs", "technical_writing", MILESTONES[4],
        "Write README, runbook, rollback plan, user and administrator guides.", "Documentation set",
        deps=["T-REVIEW", "T-QA", "T-SEC", "T-OPS"])
    add("T-RELEASE", "Release gate validation & package", "release", "release_validation", MILESTONES[4],
        "Evaluate all release gates and assemble the delivery package.", "Release record and package",
        deps=["T-DOCS"], permissions=["workspace:read"])
    return specs


def form_team(db: Session, specs: list[TaskSpec]) -> dict[str, Agent]:
    """Pick the smallest set of agents covering the needed capabilities (agent per capability via registry)."""
    cap_map = capability_to_agent_key()
    agents = {a.key: a for a in db.scalars(select(Agent).where(Agent.status == "active"))}
    chosen: dict[str, Agent] = {}
    for s in specs:
        key = cap_map.get(s.capability)
        if key and key in agents:
            chosen[s.capability] = agents[key]
    return chosen


def estimate(specs: list[TaskSpec], model: str = "claude-opus-5-5") -> dict:
    tokens_in_per = {"develop": 30000, "review": 40000, "qa": 30000, "security": 20000}
    tokens_out_per = {"develop": 16000, "review": 4000, "qa": 10000, "security": 4000}
    tin = sum(tokens_in_per.get(s.kind, 12000) for s in specs)
    tout = sum(tokens_out_per.get(s.kind, 6000) for s in specs)
    pin, pout = PRICING.get(model, PRICING["claude-opus-5-5"])
    base = tin / 1e6 * pin + tout / 1e6 * pout
    return {
        "tasks": len(specs),
        "model_reference": model,
        "estimated_tokens": {"input": tin, "output": tout},
        "cost_range_usd": [round(base * 0.7, 2), round(base * 2.0, 2)],
        "assumptions": "Range covers up to the configured correction cycles. Excludes hosting and third-party licences. "
                       "Not a fixed price; actual usage is metered.",
    }


def materialise_plan(db: Session, project: Project) -> dict:
    """(Re)create plan, milestones, tasks, dependencies, assignments, ADRs, criteria and assumptions."""
    a = project.analysis or {}
    pid, tid = project.id, project.tenant_id
    # clear previous plan (only allowed before execution starts; enforced by caller)
    for model in (TaskDependency,):
        db.execute(delete(model).where(model.task_id.in_(select(Task.id).where(Task.project_id == pid))))
    for model in (Task, Milestone, AgentAssignment, ArchitectureDecision, ProjectAcceptanceCriterion, ProjectAssumption, ProjectPlan):
        db.execute(delete(model).where(model.project_id == pid))

    specs = build_task_specs(project, a)
    team = form_team(db, specs)

    milestones = {}
    for i, name in enumerate(MILESTONES):
        m = Milestone(tenant_id=tid, project_id=pid, name=name, position=i)
        db.add(m)
        milestones[name] = m
    db.flush()

    tasks: dict[str, Task] = {}
    criteria_texts = [c["text"] if isinstance(c, dict) else str(c) for c in a.get("acceptance_criteria", [])]
    for i, s in enumerate(specs):
        agent = team.get(s.capability)
        t = Task(
            tenant_id=tid, project_id=pid, milestone_id=milestones[s.milestone].id, key=s.key, title=s.title,
            kind=s.kind, capability=s.capability, agent_id=agent.id if agent else None, objective=s.objective,
            expected_output=s.expected_output, acceptance=s.acceptance or criteria_texts[:6],
            permission_scope=s.permissions, budget_usd=s.budget, position=i, status="pending",
        )
        db.add(t)
        tasks[s.key] = t
    db.flush()
    for s in specs:
        for d in s.deps:
            if d in tasks:
                db.add(TaskDependency(task_id=tasks[s.key].id, depends_on_id=tasks[d].id))

    by_agent: dict[str, list[str]] = {}
    for cap, agent in team.items():
        by_agent.setdefault(agent.id, []).append(cap)
    orch = db.scalars(select(Agent).where(Agent.key == "orchestrator")).first()
    if orch:
        by_agent.setdefault(orch.id, ["project_management"])
    for agent_id, caps in by_agent.items():
        owned = [s.title for s in specs if s.capability in caps] or ["Coordinates the team, dependencies, retries and escalations"]
        db.add(AgentAssignment(tenant_id=tid, project_id=pid, agent_id=agent_id, capabilities=caps,
                               responsibility="; ".join(owned),
                               rationale=f"Covers required capabilities: {', '.join(caps)}"))

    for i, c in enumerate(a.get("acceptance_criteria", []), start=1):
        text = c["text"] if isinstance(c, dict) else str(c)
        pr = c.get("priority", "must") if isinstance(c, dict) else "must"
        db.add(ProjectAcceptanceCriterion(tenant_id=tid, project_id=pid, code=f"AC-{i:02d}", text=text, priority=pr))
    for asm in a.get("assumptions", []):
        text = asm["text"] if isinstance(asm, dict) else str(asm)
        risk = asm.get("risk", "low") if isinstance(asm, dict) else "low"
        db.add(ProjectAssumption(tenant_id=tid, project_id=pid, text=text, risk=risk,
                                 status="accepted" if risk == "low" else "needs_approval"))
    arch = a.get("architecture") or {}
    db.add(ArchitectureDecision(
        tenant_id=tid, project_id=pid, number=1, title="Overall architecture style and technology stack",
        context=f"Requirement domains: {', '.join(a.get('domains', [])) or 'general'}. "
                f"Customer technologies: {', '.join(a.get('technologies', [])) or 'none specified'}.",
        decision="; ".join(f"{k}: {v}" for k, v in arch.items() if k != "rationale"),
        consequences=arch.get("rationale", ""), status="proposed"))
    db.add(ArchitectureDecision(
        tenant_id=tid, project_id=pid, number=2, title="Delivery policy: pull request first",
        context="Generated changes must be reviewable and reversible.",
        decision="All changes are pushed to an isolated feature branch and proposed via pull request; protected branches are never written directly.",
        consequences="Human review is required before merge; rollback is a revert of the PR.", status="accepted"))

    est = estimate(specs)
    db.add(ProjectPlan(tenant_id=tid, project_id=pid, version=1, estimate=est, status="draft",
                       summary=f"{len(specs)} tasks across {len(MILESTONES)} milestones; team of {len(by_agent)} agents."))
    project.mode = project.mode or a.get("recommended_mode", "agent_team")
    project.status = "planned"
    return {"tasks": len(specs), "agents": len(by_agent), "estimate": est}
