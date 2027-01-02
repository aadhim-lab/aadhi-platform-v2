"""Role and permission catalogue (seeded into roles / permissions tables)."""

PERMISSIONS: dict[str, str] = {
    "platform.manage": "Manage all tenants and platform configuration",
    "tenant.manage": "Manage organisation settings, policies and budgets",
    "users.manage": "Invite users and change roles",
    "billing.view": "View usage and billing",
    "audit.view": "View audit history",
    "agents.manage": "Manage agent registry and model providers",
    "integrations.manage": "Connect GitHub, cloud and other integrations",
    "projects.create": "Create projects and submit requirements",
    "projects.view": "View projects",
    "projects.edit": "Edit project scope, plan and tasks",
    "workflow.run": "Start, pause, resume and cancel execution",
    "code.review": "Review code and pull requests",
    "qa.manage": "Manage tests and defects",
    "approvals.decide": "Approve or reject approval requests",
    "deploy.execute": "Prepare and execute deployments",
}

# rank: higher can manage lower
ROLES: dict[str, dict] = {
    "platform_owner": {"name": "Platform Owner", "scope": "platform", "rank": 100, "perms": list(PERMISSIONS)},
    "platform_super_admin": {"name": "Platform Super Administrator", "scope": "platform", "rank": 90, "perms": list(PERMISSIONS)},
    "platform_operations": {
        "name": "Platform Operations", "scope": "platform", "rank": 80,
        "perms": ["projects.view", "audit.view", "billing.view", "agents.manage", "workflow.run"],
    },
    "org_owner": {
        "name": "Organisation Owner", "scope": "tenant", "rank": 70,
        "perms": [p for p in PERMISSIONS if p != "platform.manage"],
    },
    "org_admin": {
        "name": "Organisation Administrator", "scope": "tenant", "rank": 60,
        "perms": [p for p in PERMISSIONS if p not in ("platform.manage",)],
    },
    "project_manager": {
        "name": "Project Manager", "scope": "tenant", "rank": 50,
        "perms": ["projects.create", "projects.view", "projects.edit", "workflow.run", "approvals.decide",
                  "deploy.execute", "billing.view", "qa.manage"],
    },
    "developer": {
        "name": "Developer", "scope": "tenant", "rank": 40,
        "perms": ["projects.create", "projects.view", "projects.edit", "workflow.run", "code.review"],
    },
    "reviewer": {"name": "Reviewer", "scope": "tenant", "rank": 30, "perms": ["projects.view", "code.review", "approvals.decide"]},
    "qa_engineer": {"name": "QA Engineer", "scope": "tenant", "rank": 30, "perms": ["projects.view", "qa.manage", "code.review"]},
    "read_only": {"name": "Read-only User", "scope": "tenant", "rank": 10, "perms": ["projects.view"]},
}


def role_permissions(role: str) -> set[str]:
    return set(ROLES.get(role, {}).get("perms", []))


def role_rank(role: str) -> int:
    return ROLES.get(role, {}).get("rank", 0)


def is_platform_role(role: str) -> bool:
    return ROLES.get(role, {}).get("scope") == "platform"
