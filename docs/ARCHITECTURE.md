# Architecture

ASF is a **modular monolith** with separately deployed runtime services. Module boundaries follow the PRD domains, so modules can be split into services later without changing the data model.

```
Browser ──TLS──> Traefik ──/api──> api (FastAPI, 2 workers) ──> PostgreSQL 16
                        └──/────> web (Next.js)                  ▲
                                                                 │ leases, checkpoints, jobs
                                  worker (agent runtime, Playwright) ──> model providers, GitHub
                                  redis (wake signals, rate limits)
                                  backup (nightly pg_dump, retention)
```

## Services

| Service | Responsibility | State |
|---|---|---|
| `api` | Auth, RBAC, projects, requirements, planning, approvals, integrations, admin, audit; runs migrations and seed on start | Stateless |
| `worker` | Claims ready tasks with leases, runs agents through the model gateway, scanners, gates, background jobs (screenshots, publishing, health checks) | Stateless |
| `web` | Next.js UI; proxies `/api/*` to `api` | Stateless |
| `postgres` | System of record (≈48 tenant-scoped tables) | `pgdata` volume |
| `redis` | Wake-up signals and rate-limit counters (loss is harmless) | `redisdata` volume |
| `backup` | Daily `pg_dump -Fc`, retention 14 days | `backups` volume |

## Backend modules (`backend/app`)

- `routers/` – HTTP surface under `/api/v1` (auth, projects, execution, approvals, integrations, admin, dashboard).
- `services/requirements.py` – rules engine plus optional LLM enrichment; weighted completeness score; recommended execution mode.
- `services/planner.py` – milestones, task DAG, team formation from the capability registry (`services/catalog.py`).
- `services/orchestrator.py` – state machine, ready-task promotion, progress, completion, correction loop (findings → defects → `T-FIXnn` tasks, max 2 cycles).
- `services/runtime.py` – executes one task: prompt assembly, model call, artifact extraction, static checks.
- `services/scanners.py` – secret scan, SAST rules, dependency review, syntax checks. Generated code is never executed on the host.
- `services/gates.py` – release gates (requirements, build, tests, defects, security, review, configuration, rollback, migrations, customer approval).
- `services/github.py` – GitHub REST adapter; writes only to `asf/*` branches and opens PRs (Mode A, PR-first).
- `services/model_gateway.py` – provider-neutral gateway, tenant BYOK precedence, cost accounting.
- `services/jobs.py` – durable background jobs table.

## Durability

Tasks are claimed with `SELECT … FOR UPDATE SKIP LOCKED` and a lease (`task_lease_seconds`). A heartbeat extends the lease; expired leases are reclaimed and retried up to `max_task_attempts`. Each step writes a `workflow_checkpoints` row so a run can be inspected and resumed after a crash or redeploy.

## Multi-tenancy

Every business row carries `tenant_id`. All lookups go through tenant-scoped helpers; cross-tenant access returns 404. Roles and permissions are seeded (10 roles, 15 permissions).
