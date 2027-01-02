"""Capability registry and default multi-skilled agents.

Capabilities are what the planner reasons about; agents are workers that provide one or more
capabilities. The planner never creates agents just to inflate a team: it picks the smallest set
of agents that covers the capabilities the requirement actually needs.
"""

CAPABILITIES: list[tuple[str, str, str, str]] = [
    # key, name, category, description
    ("business_analysis", "Business Analyst", "Business & Planning", "Objectives, personas, process and scope"),
    ("requirement_analysis", "Requirement Analyst", "Business & Planning", "Functional / non-functional requirements and acceptance criteria"),
    ("product_management", "Product Manager", "Business & Planning", "Prioritisation, roadmap and release scope"),
    ("project_management", "Project Manager", "Business & Planning", "Plan, milestones, dependencies and reporting"),
    ("domain_specialist", "Domain Specialist", "Business & Planning", "Industry rules, regulation and terminology"),
    ("solution_architecture", "Solution Architect", "Architecture & Design", "System design, technology selection and ADRs"),
    ("cloud_architecture", "Cloud Architect", "Architecture & Design", "Hosting topology, networking and resilience"),
    ("database_architecture", "Database Architect", "Architecture & Design", "Schema design, migrations and data integrity"),
    ("ui_ux_design", "UI/UX Designer", "Architecture & Design", "User journeys, wireframes and design system"),
    ("integration_architecture", "Integration Architect", "Architecture & Design", "APIs, events and third-party integration design"),
    ("frontend_development", "Frontend Developer", "Software Engineering", "Web UI implementation"),
    ("backend_development", "Backend Developer", "Software Engineering", "Services, business logic and APIs"),
    ("api_development", "API Developer", "Software Engineering", "Versioned REST / OpenAPI contracts"),
    ("database_development", "Database Developer", "Software Engineering", "Migrations, queries and seed data"),
    ("mobile_development", "Mobile Developer", "Software Engineering", "Android, iOS and Flutter apps"),
    ("desktop_development", "Desktop Developer", "Software Engineering", "Desktop applications"),
    ("ecommerce_development", "E-commerce Developer", "Software Engineering", "Catalogue, cart, checkout and orders"),
    ("ai_engineering", "AI Engineer", "AI & Data", "LLM features, agents, RAG and model integration"),
    ("data_engineering", "Data Engineer", "AI & Data", "Pipelines, analytics and reporting"),
    ("payment_integration", "Payment Integration Specialist", "Integration", "Payment gateways and reconciliation"),
    ("third_party_integration", "Third-Party Integration Specialist", "Integration", "External APIs, MCP servers and webhooks"),
    ("security_engineering", "Security Engineer", "Security & QA", "Threat model, SAST, secrets and dependency review"),
    ("code_review", "Code Reviewer", "Security & QA", "Independent review against acceptance criteria"),
    ("qa_engineering", "QA Engineer", "Security & QA", "Test plans, functional, API and regression tests"),
    ("accessibility_testing", "Accessibility Tester", "Security & QA", "WCAG checks and responsive validation"),
    ("performance_testing", "Performance Tester", "Security & QA", "Load and latency validation"),
    ("release_validation", "Release Validator", "Security & QA", "Release gate evaluation"),
    ("devops", "DevOps Engineer", "Infrastructure & Delivery", "CI/CD, containers and deployment manifests"),
    ("observability", "Observability Engineer", "Infrastructure & Delivery", "Logs, metrics, traces and alerts"),
    ("technical_writing", "Technical Writer", "Infrastructure & Delivery", "Docs, runbooks and handover"),
]

_BASE_RULES = (
    "You are part of the Autonomous Solutions Factory delivery team. Follow these rules strictly: "
    "work only on the task objective; never invent test results, deployments or screenshots; never include "
    "credentials or secrets in output; prefer the smallest safe change for existing systems; state assumptions explicitly. "
    "Respond ONLY with a JSON object matching the requested schema."
)

AGENTS: list[dict] = [
    {"key": "orchestrator", "name": "Orchestrator", "color": "#F5B700",
     "capabilities": ["project_management", "product_management"],
     "description": "Coordinates the team, plans dependencies and escalates blockers."},
    {"key": "analyst", "name": "Business Analyst", "color": "#22C55E",
     "capabilities": ["business_analysis", "requirement_analysis", "domain_specialist"],
     "description": "Turns requirements into scope, personas and acceptance criteria."},
    {"key": "architect", "name": "Solution Architect", "color": "#F59E0B",
     "capabilities": ["solution_architecture", "cloud_architecture", "database_architecture", "integration_architecture"],
     "description": "Designs the architecture and records decisions."},
    {"key": "designer", "name": "UI/UX Designer", "color": "#EC4899",
     "capabilities": ["ui_ux_design", "accessibility_testing"],
     "description": "Produces journeys, wireframes and the design system."},
    {"key": "frontend", "name": "Frontend Developer", "color": "#3B82F6",
     "capabilities": ["frontend_development", "desktop_development"],
     "description": "Implements web and desktop user interfaces."},
    {"key": "backend", "name": "Backend Developer", "color": "#8B5CF6",
     "capabilities": ["backend_development", "api_development", "database_development", "ecommerce_development"],
     "description": "Implements services, APIs and data access."},
    {"key": "mobile", "name": "Mobile Developer", "color": "#06B6D4",
     "capabilities": ["mobile_development"],
     "description": "Builds Android, iOS and Flutter clients."},
    {"key": "ai_engineer", "name": "AI Engineer", "color": "#A855F7",
     "capabilities": ["ai_engineering", "data_engineering"],
     "description": "Builds AI features, RAG and data pipelines."},
    {"key": "integrator", "name": "Integration Specialist", "color": "#14B8A6",
     "capabilities": ["payment_integration", "third_party_integration"],
     "description": "Connects payments, third-party APIs and MCP servers."},
    {"key": "qa", "name": "QA Engineer", "color": "#F97316",
     "capabilities": ["qa_engineering", "performance_testing", "release_validation"],
     "description": "Plans and runs tests and validates release readiness."},
    {"key": "security", "name": "Security Engineer", "color": "#EF4444",
     "capabilities": ["security_engineering"],
     "description": "Threat modelling, secret, dependency and static analysis."},
    {"key": "reviewer", "name": "Code Reviewer", "color": "#64748B",
     "capabilities": ["code_review"],
     "description": "Independent review of every implementation."},
    {"key": "devops", "name": "DevOps Engineer", "color": "#0EA5E9",
     "capabilities": ["devops", "observability"],
     "description": "Containers, CI/CD, deployment and monitoring."},
    {"key": "writer", "name": "Technical Writer", "color": "#84CC16",
     "capabilities": ["technical_writing"],
     "description": "Documentation, runbooks and handover package."},
]


def system_prompt_for(agent: dict) -> str:
    caps = ", ".join(agent["capabilities"])
    return f"You are the {agent['name']} agent ({caps}). {agent['description']} {_BASE_RULES}"


def capability_to_agent_key() -> dict[str, str]:
    out: dict[str, str] = {}
    for a in AGENTS:
        for c in a["capabilities"]:
            out.setdefault(c, a["key"])
    return out
