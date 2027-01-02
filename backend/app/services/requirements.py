"""Requirement Intelligence Engine.

Produces a structured analysis of a requirement. When a model provider is configured the model
extracts the structure; otherwise a deterministic rule-based extractor is used and the result is
labelled ``engine: "rules"``. In both cases the completeness score is computed deterministically
from which information dimensions are present - it measures available information, not the
correctness of the project.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .model_gateway import ModelError, ModelUnavailable, complete_json

DIMENSIONS: list[tuple[str, str, float, bool]] = [
    # key, label, weight, critical
    ("objective", "Business objective", 0.15, True),
    ("personas", "User personas", 0.08, False),
    ("functional", "Functional requirements", 0.20, True),
    ("non_functional", "Non-functional requirements", 0.10, False),
    ("deliverables", "Expected deliverables", 0.07, False),
    ("constraints", "Constraints", 0.05, False),
    ("infrastructure", "Existing infrastructure / hosting", 0.07, False),
    ("technologies", "Preferred technologies", 0.04, False),
    ("security", "Security & compliance", 0.09, True),
    ("integrations", "Integrations & dependencies", 0.05, False),
    ("acceptance_criteria", "Acceptance criteria", 0.10, True),
]

DOMAINS = {
    "ecommerce": ["e-commerce", "ecommerce", "shop", "store", "cart", "checkout", "catalog", "catalogue", "product listing"],
    "crm": ["crm", "customer relationship", "leads", "pipeline", "contacts", "deals"],
    "erp": ["erp", "inventory", "procurement", "manufacturing", "supply chain"],
    "hrms": ["hrms", "payroll", "employee", "attendance", "leave management", "recruitment"],
    "finance": ["finance", "accounting", "invoice", "ledger", "billing"],
    "education": ["lms", "education", "school", "course", "student", "learning"],
    "healthcare": ["healthcare", "hospital", "patient", "clinic", "ehr", "medical"],
    "saas": ["saas", "subscription", "multi-tenant", "tenant"],
    "ai": ["ai ", "artificial intelligence", "llm", "chatbot", "rag", "machine learning", "recommendation", "agent"],
    "iot": ["iot", "sensor", "device telemetry", "industrial"],
    "website": ["website", "landing page", "corporate site", "portal", "blog"],
    "analytics": ["dashboard", "analytics", "report", "bi ", "kpi"],
}

CAPABILITY_TRIGGERS = {
    "frontend_development": ["web", "ui", "dashboard", "portal", "website", "page", "screen", "frontend", "app"],
    "backend_development": ["api", "backend", "server", "database", "login", "auth", "crm", "erp", "platform", "workflow"],
    "database_development": ["database", "data", "records", "crm", "erp", "inventory", "orders", "reports"],
    "ui_ux_design": ["ui", "ux", "design", "dashboard", "screen", "mobile", "website", "portal"],
    "mobile_development": ["mobile", "android", "ios", "iphone", "ipad", "flutter", "react native", "apk", "play store",
                           "app store", "testflight"],
    "desktop_development": ["desktop", "windows app", "electron"],
    "ai_engineering": ["ai", "llm", "chatbot", "rag", "recommendation", "machine learning", "agent", "nlp", "ocr",
                       "extract data", "extracts data", "extract the data", "extracts the data", "data extraction", "scan receipt", "scan document",
                       "document scan", "text extraction", "extract text", "extracts text", "image text", "extract tasks",
                       "suggest tasks", "suggests tasks"],
    "payment_integration": ["payment", "stripe", "razorpay", "paypal", "checkout", "subscription billing"],
    "third_party_integration": ["integrat", "webhook", "third-party", "slack", "jira", "salesforce", "mcp", "erp sync",
                                "onedrive", "sharepoint", "excel", "google sheets", "microsoft 365", "office 365",
                                "external database", "external db", "existing database", "sql server", "oracle",
                                "google drive", "gdrive", "video call", "video meeting", "video conferencing",
                                "video conference", "webrtc", "livekit", "zoom"],
    "ecommerce_development": ["e-commerce", "ecommerce", "cart", "checkout", "catalog"],
    "data_engineering": ["analytics", "etl", "pipeline", "warehouse", "reporting"],
    "devops": ["deploy", "docker", "kubernetes", "ci/cd", "cloud", "aws", "azure", "gcp", "vps", "hosting"],
    "performance_testing": ["performance", "load", "latency", "scal", "concurrent", "uptime"],
    "accessibility_testing": ["accessib", "wcag", "a11y"],
}

_SECURITY = ["security", "secure", "gdpr", "hipaa", "pci", "soc 2", "soc2", "iso 27001", "encryption", "mfa", "sso",
             "compliance", "audit", "role", "permission", "authentication", "login"]
_NFR = ["performance", "uptime", "availability", "latency", "scalab", "load time", "response time", "99.", "concurrent",
        "responsive", "accessib", "seo", "backup"]
_INFRA = ["aws", "azure", "gcp", "google cloud", "vps", "hostinger", "kubernetes", "docker", "on-prem", "server",
          "domain", "cloudflare", "hosting", "existing"]
_TECH = ["react", "next.js", "nextjs", "vue", "angular", "python", "django", "fastapi", "node", "express", "java",
         "spring", ".net", "php", "laravel", "flutter", "postgres", "mysql", "mongodb", "redis", "typescript", "go "]
_INTEGRATION = ["stripe", "razorpay", "paypal", "slack", "teams", "jira", "salesforce", "sap", "github", "api",
                "webhook", "sms", "email", "whatsapp", "maps", "oauth", "integrat"]
_PERSONA = re.compile(r"\b(admin(?:istrator)?s?|customers?|users?|managers?|employees?|students?|teachers?|patients?|"
                      r"doctors?|vendors?|sellers?|buyers?|agents?|staff|guests?|members?|operators?|partners?)\b", re.I)


def _has(text: str, words: list[str]) -> list[str]:
    t = text.lower()
    return [w for w in words if has_keyword(t, w)]


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+|;\s+", text)
    return [p.strip(" -•*\t") for p in parts if len(p.strip()) > 8]


# Keywords that are deliberately word stems ("integrat" -> integrate/integration); all others match whole words,
# optionally pluralised, so that e.g. "ai" does not match "email" and "app" does not match "approve".
_STEMS = {"integrat", "scal", "scalab", "accessib", "99."}
_KW_CACHE: dict[str, re.Pattern] = {}


def has_keyword(text_lower: str, kw: str) -> bool:
    pat = _KW_CACHE.get(kw)
    if pat is None:
        k = kw.strip()
        tail = "" if k in _STEMS else r"(?:s|es)?(?![a-z0-9])"
        head = r"(?<![a-z0-9])" if k[:1].isalnum() else ""
        pat = _KW_CACHE[kw] = re.compile(head + re.escape(k) + tail)
    return bool(pat.search(text_lower))


def detect_domains(text: str) -> list[str]:
    t = text.lower()
    return [d for d, kws in DOMAINS.items() if any(has_keyword(t, k) for k in kws)]


# "No admin web app, no payments" or "without third-party sign-in" excludes those things: a requirement that
# rules something out must never get it planned in (governance: never silently change scope).
_NEGATED = re.compile(r"(?<![a-z0-9])(?:no|not|without|excluding|except|never|don't need|do not need|"
                      r"doesn't need|does not need|out of scope:?)\s+[^.;:!?\n]*", re.I)


def excluded_text(text: str) -> str:
    """The parts of a requirement that say what is NOT wanted ("no admin web app, no payments")."""
    return " ".join(m.group(0) for m in _NEGATED.finditer(text)).lower()


def required_capabilities(text: str, kind: str) -> list[str]:
    excluded = excluded_text(text)
    t = _NEGATED.sub(" ", text).lower()
    caps = {"business_analysis", "requirement_analysis", "solution_architecture", "code_review", "qa_engineering",
            "security_engineering", "technical_writing", "project_management", "release_validation"}
    for cap, kws in CAPABILITY_TRIGGERS.items():
        if any(has_keyword(t, k) for k in kws):
            caps.add(cap)
    no_web = any(has_keyword(excluded, k) for k in ("admin", "web", "website"))
    if "mobile_development" in caps and not no_web:  # usual: a web admin console and public site with store links
        caps.add("frontend_development")
    if "mobile_development" in caps and no_web and not any(
            has_keyword(t, k) for k in ("web", "website", "portal", "dashboard", "frontend", "browser")):
        caps.discard("frontend_development")  # the phone app is the whole user interface
    if caps & {"frontend_development", "mobile_development"}:
        caps.add("ui_ux_design")
        static_site = any(has_keyword(t, k) for k in ("static", "landing page", "brochure")) and not any(
            has_keyword(t, k) for k in ("login", "account", "database", "booking", "order", "payment", "user"))
        if not static_site:  # an interactive app needs a backend to store its data
            caps.update({"backend_development", "database_development"})
    if kind in ("enhancement", "defect"):
        caps.update({"backend_development", "code_review"})
    if not caps & {"frontend_development", "backend_development", "mobile_development", "desktop_development"}:
        caps.add("backend_development")
    return sorted(caps)


def completeness(analysis: dict) -> dict:
    present, missing, missing_critical = [], [], []
    score = 0.0
    for key, label, weight, critical in DIMENSIONS:
        val = analysis.get(key)
        ok = bool(val) and (not isinstance(val, (list, dict)) or len(val) > 0)
        if key == "functional" and isinstance(val, list):
            ok = len(val) >= 2
        if ok:
            score += weight
            present.append(label)
        else:
            missing.append(label)
            if critical:
                missing_critical.append(label)
    return {
        "score": round(score * 100),
        "present": present,
        "missing": missing,
        "missing_critical": missing_critical,
        "note": "Indicates how much information is available, not whether the project will succeed.",
    }


def recommend_mode(caps: list[str], functional_count: int, kind: str) -> tuple[str, str]:
    build_caps = [c for c in caps if c.endswith("_development") or c in ("ai_engineering", "payment_integration",
                                                                         "third_party_integration", "data_engineering")]
    if len(build_caps) <= 1 and functional_count <= 3 and kind != "new_domain":
        return "single_agent", "Small, independent scope covered by one capability."
    if len(build_caps) >= 6 or functional_count >= 25:
        return "programme", "Large multi-stream scope requiring several coordinated teams."
    return "agent_team", "Multi-specialist delivery with coordinated dependencies."


def rules_analysis(text: str, kind: str, name: str) -> dict:
    sents = _sentences(text)
    t = text.lower()
    functional = [s for s in sents if re.search(r"\b(must|should|need|allow|support|enable|provide|can|able to|"
                                                r"manage|create|track|view|build|add|integrat)\w*\b", s, re.I)]
    if not functional and sents:
        functional = sents[:6]
    nfr = [s for s in sents if _has(s, _NFR)]
    security = [s for s in sents if _has(s, _SECURITY)]
    personas = sorted({m.group(1).lower().rstrip("s") for m in _PERSONA.finditer(text)})
    integrations = sorted(set(_has(text, _INTEGRATION)) - {"api", "integrat"})
    infra = _has(text, _INFRA)
    tech = _has(text, _TECH)
    domains = detect_domains(text)
    caps = required_capabilities(text, kind)
    ac = [s for s in sents if re.search(r"\b(accept|criteria|must|within|less than|<|at least|uptime|%)\b", s, re.I)]

    assumptions: list[dict] = []
    if not security:
        assumptions.append({"text": "Standard role-based access control, HTTPS and encrypted secrets apply.", "risk": "low"})
    if not nfr:
        assumptions.append({"text": "Target p95 API latency under 500 ms and 99.5% monthly availability.", "risk": "low"})
    if not infra:
        assumptions.append({"text": "Delivered as Docker containers deployable to a customer VPS or cloud.", "risk": "low"})
    if not tech:
        assumptions.append({"text": "Platform-recommended stack (Next.js + FastAPI + PostgreSQL) unless the customer mandates otherwise.",
                            "risk": "low"})
    if "payment" in t and "pci" not in t:
        assumptions.append({"text": "Card data handled only by a PCI-DSS compliant payment provider (no card storage).", "risk": "medium"})
    if any(x in t for x in ("patient", "medical", "health")) and "hipaa" not in t:
        assumptions.append({"text": "Health data residency and HIPAA/GDPR applicability must be confirmed.", "risk": "high"})

    criteria = [{"text": s, "priority": "must"} for s in ac[:8]]
    for f in functional[:10]:
        if len(criteria) >= 12:
            break
        if not any(f == c["text"] for c in criteria):
            criteria.append({"text": f"Verified: {f}", "priority": "must"})
    criteria.append({"text": "All mandatory automated checks pass and no release-blocking defect remains open.", "priority": "must"})
    criteria.append({"text": "No credentials or secrets present in source, logs or artifacts.", "priority": "must"})

    risks = []
    if "payment" in t:
        risks.append({"text": "Payment flows need provider sandbox credentials and PCI scope review.", "level": "medium"})
    if kind in ("enhancement", "defect"):
        risks.append({"text": "Changes to an existing system may regress unrelated features; baseline and regression tests required.",
                      "level": "medium"})
    if "ai" in domains:
        risks.append({"text": "AI output quality and cost depend on the selected model provider.", "level": "medium"})
    if not security:
        risks.append({"text": "Security and compliance requirements were not specified.", "level": "medium"})

    return {
        "engine": "rules",
        "summary": (sents[0] if sents else text[:200]),
        "objective": sents[0] if sents else "",
        "personas": personas,
        "functional": functional[:30],
        "non_functional": nfr,
        "deliverables": ["Source code", "Database migrations", "Automated tests", "Deployment manifests",
                         "Architecture & ADRs", "Runbook and handover"],
        "constraints": [s for s in sents if _has(s, ["budget", "deadline", "must use", "only", "within", "existing"])],
        "infrastructure": infra,
        "technologies": tech,
        "security": security,
        "integrations": integrations,
        "domains": domains,
        "required_capabilities": caps,
        "acceptance_criteria": criteria,
        "assumptions": assumptions,
        "risks": risks,
        "scope_in": functional[:12],
        "scope_out": ["Production deployment without approval", "Purchasing paid third-party services without approval"],
    }


_SCHEMA_HINT = """Return JSON with keys:
summary (string), objective (string), personas (string[]), functional (string[]), non_functional (string[]),
deliverables (string[]), constraints (string[]), infrastructure (string[]), technologies (string[]), security (string[]),
integrations (string[]), domains (string[]), acceptance_criteria ({text, priority: must|should|could}[]),
assumptions ({text, risk: low|medium|high}[]), risks ({text, level: low|medium|high}[]), scope_in (string[]), scope_out (string[]),
architecture ({style, frontend, backend, database, hosting, rationale}), open_questions (string[]).
Only include information present in or directly implied by the requirement; put guesses in assumptions."""


def analyse(db: Session, tenant_id: str, text: str, kind: str, name: str, repo_summary: str = "",
            use_model: bool = True) -> tuple[dict, dict | None]:
    """Return (analysis, usage). usage is None for the rule engine."""
    base = rules_analysis(text, kind, name)
    usage = None
    try:
        if not use_model:
            raise ModelUnavailable("rules only")
        prompt = (f"Project type: {kind}\nProject name: {name}\n"
                  + (f"Existing repository discovery:\n{repo_summary}\n" if repo_summary else "")
                  + f"Requirement:\n<<<\n{text[:60000]}\n>>>\n\n{_SCHEMA_HINT}")
        res = complete_json(db, tenant_id, "You are a senior business and requirements analyst. Respond only with JSON.",
                            prompt, role="general", max_tokens=8000, effort="medium")
        out, data = res.completion, res.data
        merged = {**base, **{k: v for k, v in data.items() if v}}
        merged["engine"] = f"model:{out.model}"
        merged["required_capabilities"] = sorted(set(base["required_capabilities"])
                                                 | set(required_capabilities(" ".join(map(str, data.get("functional", []))), kind)))
        usage = {"model": out.model, "tokens_in": out.tokens_in, "tokens_out": out.tokens_out, "cost_usd": out.cost_usd}
        base = merged
    except (ModelUnavailable, ModelError) as e:
        if use_model:
            base["engine_note"] = str(e)
    base["completeness"] = completeness(base)
    mode, why = recommend_mode(base["required_capabilities"], len(base.get("functional", [])), kind)
    base["recommended_mode"] = mode
    base["mode_rationale"] = why
    base.setdefault("architecture", default_architecture(base, kind))
    return base, usage


def default_architecture(a: dict, kind: str) -> dict:
    caps = set(a.get("required_capabilities", []))
    tech = " ".join(a.get("technologies", []))
    return {
        "style": "Existing architecture preserved; minimal change" if kind in ("enhancement", "defect")
        else "Modular monolith with separately scalable workers",
        "frontend": "Next.js + TypeScript" if "frontend_development" in caps and not any(x in tech for x in ("vue", "angular")) else
        ("Customer-mandated: " + tech if tech else "Not required"),
        "backend": "Python FastAPI" if not any(x in tech for x in ("node", "django", "spring", "laravel", ".net")) else "Customer-mandated: " + tech,
        "database": "PostgreSQL" if not any(x in tech for x in ("mysql", "mongodb")) else "Customer-mandated: " + tech,
        "hosting": ", ".join(a.get("infrastructure", [])) or "Docker Compose on VPS / any container platform",
        "rationale": "Proven, maintainable stack with strong typing, OpenAPI contracts and container portability.",
    }


def requirement_text(db: Session, proj) -> str:
    from ..models import ProjectRequirement

    reqs = db.scalars(select(ProjectRequirement).where(ProjectRequirement.project_id == proj.id)
                      .order_by(ProjectRequirement.created_at)).all()
    parts = []
    for r in reqs:
        if r.source == "url":
            parts.append(f"Reference URL: {r.reference}")
        elif r.source == "file":
            parts.append(f"From document {r.reference}:\n{r.content}")
        else:
            parts.append(r.content)
    return "\n\n".join(x for x in parts if x.strip())


def repo_summary(db: Session, proj) -> str:
    from ..models import Repository

    if proj.repository_id:
        repo = db.get(Repository, proj.repository_id)
        if repo and repo.discovery:
            d = repo.discovery
            return f"{repo.full_name}: stack {d.get('stack')}, languages {list((d.get('languages') or {}).keys())}"
    return ""


def apply_analysis(proj, analysis: dict) -> None:
    proj.analysis = analysis
    proj.completeness = analysis["completeness"]["score"]
    proj.mode = analysis["recommended_mode"]
