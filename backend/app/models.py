"""ASF core data model.

Every customer-owned record carries ``tenant_id``. Credentials are only ever stored
encrypted (``*_enc`` columns) and are never returned by the API.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class TenantScoped(TimestampMixin):
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(32), ForeignKey("tenants.id", ondelete="CASCADE"), index=True)


class ProjectScoped(TenantScoped):
    project_id: Mapped[str] = mapped_column(String(32), ForeignKey("projects.id", ondelete="CASCADE"), index=True)


# --------------------------------------------------------------------------- identity & tenancy
class Tenant(TimestampMixin, Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    plan: Mapped[str] = mapped_column(String(40), default="enterprise")
    status: Mapped[str] = mapped_column(String(20), default="active")
    monthly_budget_usd: Mapped[float] = mapped_column(Float, default=500.0)
    max_concurrent_tasks: Mapped[int] = mapped_column(Integer, default=4)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)


class Role(Base):
    __tablename__ = "roles"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    scope: Mapped[str] = mapped_column(String(20))  # platform | tenant
    rank: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str] = mapped_column(Text, default="")


class Permission(Base):
    __tablename__ = "permissions"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    description: Mapped[str] = mapped_column(Text, default="")


class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_key: Mapped[str] = mapped_column(String(40), ForeignKey("roles.key", ondelete="CASCADE"), primary_key=True)
    permission_key: Mapped[str] = mapped_column(
        String(60), ForeignKey("permissions.key", ondelete="CASCADE"), primary_key=True
    )


class User(TenantScoped, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(40), ForeignKey("roles.key"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mfa_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class Policy(TenantScoped, Base):
    __tablename__ = "policies"
    __table_args__ = (UniqueConstraint("tenant_id", "key"),)
    key: Mapped[str] = mapped_column(String(80))
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    description: Mapped[str] = mapped_column(Text, default="")


class ModelProvider(TenantScoped, Base):
    """Bring-your-own-key model configuration for a tenant."""

    __tablename__ = "model_providers"
    provider: Mapped[str] = mapped_column(String(30))  # anthropic | openai | ollama | openai_compatible
    model: Mapped[str] = mapped_column(String(120))
    base_url: Mapped[str] = mapped_column(String(500), default="")
    api_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="unverified")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# --------------------------------------------------------------------------- projects & requirements
class Project(TenantScoped, Base):
    __tablename__ = "projects"
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30), default="new_product")  # new_product|enhancement|defect|new_domain
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)
    mode: Mapped[str | None] = mapped_column(String(30), nullable=True)  # single_agent|agent_team|programme
    objective: Mapped[str] = mapped_column(Text, default="")
    completeness: Mapped[float] = mapped_column(Float, default=0.0)
    analysis: Mapped[dict] = mapped_column(JSON, default=dict)
    budget_usd: Mapped[float] = mapped_column(Float, default=50.0)
    spent_usd: Mapped[float] = mapped_column(Float, default=0.0)
    delivery_policy: Mapped[str] = mapped_column(String(30), default="pr_first")
    target_branch: Mapped[str] = mapped_column(String(200), default="")
    repository_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("repositories.id", ondelete="SET NULL"), nullable=True
    )
    correlation_id: Mapped[str] = mapped_column(String(32), default=new_id)
    created_by: Mapped[str | None] = mapped_column(String(32), ForeignKey("users.id", ondelete="SET NULL"))
    progress: Mapped[float] = mapped_column(Float, default=0.0)


class ProjectRequirement(ProjectScoped, Base):
    __tablename__ = "project_requirements"
    source: Mapped[str] = mapped_column(String(20))  # text|file|url|repository
    content: Mapped[str] = mapped_column(Text, default="")
    reference: Mapped[str] = mapped_column(String(1000), default="")
    artifact_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class ProjectAssumption(ProjectScoped, Base):
    __tablename__ = "project_assumptions"
    text: Mapped[str] = mapped_column(Text)
    risk: Mapped[str] = mapped_column(String(20), default="low")
    status: Mapped[str] = mapped_column(String(20), default="proposed")


class ProjectAcceptanceCriterion(ProjectScoped, Base):
    __tablename__ = "project_acceptance_criteria"
    code: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(20), default="must")
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|verified|failed
    verification: Mapped[str] = mapped_column(Text, default="")


class ArchitectureDecision(ProjectScoped, Base):
    __tablename__ = "project_architecture_decisions"
    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    context: Mapped[str] = mapped_column(Text, default="")
    decision: Mapped[str] = mapped_column(Text, default="")
    consequences: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="proposed")


class ProjectPlan(ProjectScoped, Base):
    __tablename__ = "project_plans"
    version: Mapped[int] = mapped_column(Integer, default=1)
    summary: Mapped[str] = mapped_column(Text, default="")
    estimate: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="draft")


class Milestone(ProjectScoped, Base):
    __tablename__ = "project_milestones"
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="pending")


class Task(ProjectScoped, Base):
    __tablename__ = "project_tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "key"),
        Index("ix_tasks_dispatch", "status", "lease_until"),
    )
    milestone_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("project_milestones.id", ondelete="SET NULL"), nullable=True
    )
    key: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(30), default="develop")  # analyse|design|develop|review|qa|security|docs|release
    capability: Mapped[str] = mapped_column(String(60))
    agent_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("agents.id", ondelete="SET NULL"))
    objective: Mapped[str] = mapped_column(Text, default="")
    input_context: Mapped[dict] = mapped_column(JSON, default=dict)
    expected_output: Mapped[str] = mapped_column(Text, default="")
    acceptance: Mapped[list] = mapped_column(JSON, default=list)
    permission_scope: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    # pending|ready|running|review|done|failed|blocked|cancelled
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    budget_usd: Mapped[float] = mapped_column(Float, default=2.0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    leased_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), default=new_id)
    output: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    correction_of: Mapped[str | None] = mapped_column(String(32), nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TaskDependency(Base):
    __tablename__ = "project_task_dependencies"
    task_id: Mapped[str] = mapped_column(String(32), ForeignKey("project_tasks.id", ondelete="CASCADE"), primary_key=True)
    depends_on_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("project_tasks.id", ondelete="CASCADE"), primary_key=True
    )


# --------------------------------------------------------------------------- agents
class AgentCapability(Base):
    __tablename__ = "agent_capabilities"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(Text, default="")
    tools: Mapped[list] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Agent(TimestampMixin, Base):
    __tablename__ = "agents"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True)
    key: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    capabilities: Mapped[list] = mapped_column(JSON, default=list)
    color: Mapped[str] = mapped_column(String(20), default="#3B82F6")
    status: Mapped[str] = mapped_column(String(20), default="active")
    max_concurrency: Mapped[int] = mapped_column(Integer, default=4)
    versions: Mapped[list[AgentVersion]] = relationship(back_populates="agent", cascade="all, delete-orphan")


class AgentVersion(TimestampMixin, Base):
    __tablename__ = "agent_versions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    agent_id: Mapped[str] = mapped_column(String(32), ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    version: Mapped[str] = mapped_column(String(20))
    system_prompt: Mapped[str] = mapped_column(Text)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    agent: Mapped[Agent] = relationship(back_populates="versions")


class AgentAssignment(ProjectScoped, Base):
    __tablename__ = "agent_assignments"
    agent_id: Mapped[str] = mapped_column(String(32), ForeignKey("agents.id", ondelete="CASCADE"))
    capabilities: Mapped[list] = mapped_column(JSON, default=list)
    responsibility: Mapped[str] = mapped_column(Text, default="")
    rationale: Mapped[str] = mapped_column(Text, default="")


class AgentSession(ProjectScoped, Base):
    __tablename__ = "agent_sessions"
    agent_id: Mapped[str] = mapped_column(String(32), ForeignKey("agents.id", ondelete="CASCADE"))
    task_id: Mapped[str] = mapped_column(String(32), ForeignKey("project_tasks.id", ondelete="CASCADE"), index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="running")
    model: Mapped[str] = mapped_column(String(120), default="")
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentMessage(ProjectScoped, Base):
    __tablename__ = "agent_messages"
    session_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("agent_sessions.id", ondelete="CASCADE"))
    task_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("project_tasks.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("agents.id", ondelete="SET NULL"))
    level: Mapped[str] = mapped_column(String(10), default="info")
    kind: Mapped[str] = mapped_column(String(20), default="log")  # log|output|handoff|human
    content: Mapped[str] = mapped_column(Text)


# --------------------------------------------------------------------------- workflow
class WorkflowRun(ProjectScoped, Base):
    __tablename__ = "workflow_runs"
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|paused|completed|failed|cancelled
    trigger: Mapped[str] = mapped_column(String(40), default="manual")
    started_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowCheckpoint(ProjectScoped, Base):
    __tablename__ = "workflow_checkpoints"
    run_id: Mapped[str] = mapped_column(String(32), ForeignKey("workflow_runs.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    event: Mapped[str] = mapped_column(String(60))
    state: Mapped[dict] = mapped_column(JSON, default=dict)


class IdempotencyRecord(TimestampMixin, Base):
    __tablename__ = "idempotency_records"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(32), index=True)
    endpoint: Mapped[str] = mapped_column(String(200))
    status_code: Mapped[int] = mapped_column(Integer)
    response: Mapped[dict] = mapped_column(JSON, default=dict)


# --------------------------------------------------------------------------- git
class RepositoryConnection(TenantScoped, Base):
    __tablename__ = "repository_connections"
    provider: Mapped[str] = mapped_column(String(20), default="github")
    account_login: Mapped[str] = mapped_column(String(200), default="")
    token_enc: Mapped[str] = mapped_column(Text)
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Repository(TenantScoped, Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("tenant_id", "full_name"),)
    connection_id: Mapped[str] = mapped_column(String(32), ForeignKey("repository_connections.id", ondelete="CASCADE"))
    full_name: Mapped[str] = mapped_column(String(300))
    default_branch: Mapped[str] = mapped_column(String(200), default="main")
    private: Mapped[bool] = mapped_column(Boolean, default=True)
    url: Mapped[str] = mapped_column(String(500), default="")
    permissions: Mapped[dict] = mapped_column(JSON, default=dict)
    discovery: Mapped[dict] = mapped_column(JSON, default=dict)


class Branch(ProjectScoped, Base):
    __tablename__ = "branches"
    repository_id: Mapped[str] = mapped_column(String(32), ForeignKey("repositories.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(250))
    base: Mapped[str] = mapped_column(String(250))
    base_sha: Mapped[str] = mapped_column(String(64), default="")
    protected: Mapped[bool] = mapped_column(Boolean, default=False)


class Commit(ProjectScoped, Base):
    __tablename__ = "commits"
    repository_id: Mapped[str] = mapped_column(String(32), ForeignKey("repositories.id", ondelete="CASCADE"))
    branch: Mapped[str] = mapped_column(String(250))
    sha: Mapped[str] = mapped_column(String(64), default="")
    message: Mapped[str] = mapped_column(Text)
    files: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="pushed")  # pending|pushed|failed
    task_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class PullRequest(ProjectScoped, Base):
    __tablename__ = "pull_requests"
    repository_id: Mapped[str] = mapped_column(String(32), ForeignKey("repositories.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(300))
    url: Mapped[str] = mapped_column(String(500), default="")
    head: Mapped[str] = mapped_column(String(250))
    base: Mapped[str] = mapped_column(String(250))
    state: Mapped[str] = mapped_column(String(20), default="open")
    checks: Mapped[dict] = mapped_column(JSON, default=dict)


class BuildRun(ProjectScoped, Base):
    __tablename__ = "build_runs"
    commit_sha: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(20), default="queued")
    log: Mapped[str] = mapped_column(Text, default="")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# --------------------------------------------------------------------------- QA & security
class TestSuite(ProjectScoped, Base):
    __tablename__ = "test_suites"
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30))  # static|unit|api|e2e|accessibility|security
    criteria_codes: Mapped[list] = mapped_column(JSON, default=list)


class TestRun(ProjectScoped, Base):
    __tablename__ = "test_runs"
    suite_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("test_suites.id", ondelete="SET NULL"))
    task_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    commit_sha: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(20))  # passed|failed|error
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    report: Mapped[dict] = mapped_column(JSON, default=dict)


class Defect(ProjectScoped, Base):
    __tablename__ = "defects"
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(20), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="open")  # open|fixing|resolved|wont_fix|superseded
    release_blocking: Mapped[bool] = mapped_column(Boolean, default=False)
    source_task_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    fix_task_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class SecurityFinding(ProjectScoped, Base):
    __tablename__ = "security_findings"
    scanner: Mapped[str] = mapped_column(String(40))
    rule: Mapped[str] = mapped_column(String(120))
    severity: Mapped[str] = mapped_column(String(20))
    file: Mapped[str] = mapped_column(String(500), default="")
    line: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open")


# --------------------------------------------------------------------------- artifacts & evidence
class Artifact(ProjectScoped, Base):
    __tablename__ = "artifacts"
    task_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(30))  # source|document|diagram|screenshot|report|upload|package
    name: Mapped[str] = mapped_column(String(300))
    path: Mapped[str] = mapped_column(String(600))
    mime: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class VisualEvidence(ProjectScoped, Base):
    __tablename__ = "visual_evidence"
    artifact_id: Mapped[str] = mapped_column(String(32), ForeignKey("artifacts.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(String(1000))
    route: Mapped[str] = mapped_column(String(500), default="/")
    viewport: Mapped[str] = mapped_column(String(20))
    environment: Mapped[str] = mapped_column(String(40), default="preview")
    commit_sha: Mapped[str] = mapped_column(String(64), default="")
    scenario: Mapped[str] = mapped_column(String(300), default="")
    phase: Mapped[str] = mapped_column(String(20), default="current")  # baseline|after|current
    result: Mapped[str] = mapped_column(String(20), default="captured")
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- governance & delivery
class Approval(ProjectScoped, Base):
    __tablename__ = "approvals"
    kind: Mapped[str] = mapped_column(String(30))  # scope|budget|architecture|deployment|integration|destructive
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text, default="")
    risk: Mapped[str] = mapped_column(String(20), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    requested_by: Mapped[str] = mapped_column(String(80), default="system")
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    comment: Mapped[str] = mapped_column(Text, default="")


class Deployment(ProjectScoped, Base):
    __tablename__ = "deployments"
    environment: Mapped[str] = mapped_column(String(30), default="production")
    target: Mapped[str] = mapped_column(String(60))  # vps|docker|aws|azure|gcp|k8s
    status: Mapped[str] = mapped_column(String(20), default="prepared")
    # prepared|awaiting_approval|deploying|verifying|live|failed|rolled_back
    url: Mapped[str] = mapped_column(String(500), default="")
    commit_sha: Mapped[str] = mapped_column(String(64), default="")
    manifest: Mapped[dict] = mapped_column(JSON, default=dict)
    health: Mapped[dict] = mapped_column(JSON, default=dict)
    approval_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rollback_ref: Mapped[str] = mapped_column(String(200), default="")


class ReleaseRecord(ProjectScoped, Base):
    __tablename__ = "release_records"
    version: Mapped[str] = mapped_column(String(40))
    gates: Mapped[dict] = mapped_column(JSON, default=dict)
    passed: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str] = mapped_column(Text, default="")
    package_artifact_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class CloudConnection(TenantScoped, Base):
    __tablename__ = "cloud_connections"
    provider: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(200))
    account_ref: Mapped[str] = mapped_column(String(300), default="")
    regions: Mapped[list] = mapped_column(JSON, default=list)
    credentials_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="unverified")


class UsageRecord(TenantScoped, Base):
    __tablename__ = "usage_records"
    project_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    task_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    kind: Mapped[str] = mapped_column(String(30))  # model_tokens|browser_seconds|sandbox_seconds|storage_bytes
    quantity: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(20))
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class BillingRecord(TenantScoped, Base):
    __tablename__ = "billing_records"
    period: Mapped[str] = mapped_column(String(7))  # YYYY-MM
    amount_usd: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="open")
    lines: Mapped[list] = mapped_column(JSON, default=list)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_label: Mapped[str] = mapped_column(String(200), default="")
    action: Mapped[str] = mapped_column(String(80), index=True)
    resource_type: Mapped[str] = mapped_column(String(60), default="")
    resource_id: Mapped[str] = mapped_column(String(64), default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    correlation_id: Mapped[str] = mapped_column(String(64), default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Notification(TenantScoped, Base):
    __tablename__ = "notifications"
    user_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    kind: Mapped[str] = mapped_column(String(30), default="info")
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str] = mapped_column(String(500), default="")
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BackgroundJob(TenantScoped, Base):
    """Durable queue for non-task work (browser capture, repository discovery, publication, health checks)."""

    __tablename__ = "background_jobs"
    __table_args__ = (Index("ix_jobs_dispatch", "status", "run_after"),)
    project_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True)
    kind: Mapped[str] = mapped_column(String(40))  # capture|discover|publish|health_check
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|done|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")


# --------------------------------------------------------------------------- customer systems & mobile delivery
class ProjectConnection(ProjectScoped, Base):
    """A customer system the generated application uses: an external database, an app integration (OneDrive Excel,
    Google Sheets, document extraction) or a store / signing account for mobile delivery. Secrets are stored
    encrypted and are never sent to a model or returned by the API."""

    __tablename__ = "project_connections"
    __table_args__ = (UniqueConstraint("project_id", "kind", "name"),)
    kind: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80), default="default")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    secrets_enc: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="untested")  # untested|verified|reachable|failed
    last_test: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class MobileBuild(ProjectScoped, Base):
    """One CI build of the generated mobile app (Android APK/AAB or iPhone simulator/IPA) on the customer's GitHub."""

    __tablename__ = "mobile_builds"
    platform: Mapped[str] = mapped_column(String(20))  # android|ios
    purpose: Mapped[str] = mapped_column(String(20), default="test")  # test|store
    status: Mapped[str] = mapped_column(String(30), default="queued")
    # queued|awaiting_approval|building|succeeded|failed|published|rejected
    ref: Mapped[str] = mapped_column(String(250), default="")
    commit_sha: Mapped[str] = mapped_column(String(64), default="")
    run_id: Mapped[int] = mapped_column(BigInteger, default=0)
    run_url: Mapped[str] = mapped_column(String(500), default="")
    artifacts: Mapped[list] = mapped_column(JSON, default=list)  # [{artifact_id, name, kind, size}]
    store: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    approval_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class AppPreview(ProjectScoped, Base):
    """A temporary running copy of the generated app, for trying it before anything is pushed to GitHub."""

    __tablename__ = "app_previews"
    key: Mapped[str] = mapped_column(String(32), unique=True)  # secret part of the preview link
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|building|starting|running|failed|stopped
    step: Mapped[str] = mapped_column(String(200), default="")
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    build_log: Mapped[str] = mapped_column(Text, default="")
    app_log: Mapped[str] = mapped_column(Text, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class QuoteRequest(TenantScoped, Base):
    """A customer's request for a price quote. Customers never see price amounts; the platform team replies."""

    __tablename__ = "quote_requests"
    project_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("projects.id", ondelete="SET NULL"),
                                                   nullable=True, index=True)
    requested_by: Mapped[str | None] = mapped_column(String(32), ForeignKey("users.id", ondelete="SET NULL"),
                                                     nullable=True)
    contact_email: Mapped[str] = mapped_column(String(254), default="")
    contact_name: Mapped[str] = mapped_column(String(200), default="")
    company: Mapped[str] = mapped_column(String(200), default="")
    source: Mapped[str] = mapped_column(String(20), default="app")  # app|website
    ip_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    topic: Mapped[str] = mapped_column(String(40), default="project")  # project|plan|budget|launch|scale|enterprise
    message: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open")  # open|quoted|closed
    reply: Mapped[str] = mapped_column(Text, default="")
    replied_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
