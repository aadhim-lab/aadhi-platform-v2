# ADR 0001: Modular monolith with separate runtime services

**Status:** Accepted

**Context.** The PRD describes many domains (intake, planning, agents, orchestration, quality, release, admin). Splitting each into its own network service on day one adds deployment, consistency and latency cost on a single VPS.

**Decision.** One FastAPI codebase with strict module boundaries (`routers/`, `services/`), deployed as separate containers by runtime role: `api`, `worker`, `web`, plus Postgres, Redis and backup. Modules share one database with tenant-scoped tables.

**Consequences.** Transactions stay simple and consistent. Modules can be extracted later along existing boundaries. Scaling is per role (more workers) rather than per domain.
