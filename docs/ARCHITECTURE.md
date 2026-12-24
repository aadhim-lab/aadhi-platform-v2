# Architecture

ASF runs as independently deployable, stateless services around a shared PostgreSQL system of record. Each service is
configured only through environment variables and can be scaled or moved to another server on its own (see
"Portability" below). Inside the api, module boundaries follow the PRD domains.

```
Browser ──TLS──> Traefik ──/api──> api (FastAPI, 2 workers) ──> PostgreSQL 16
                        └──/────> web (Next.js)                  ▲
                                                                 │ leases, checkpoints, jobs
                                  worker (agent tasks) ──────────> model providers (Ollama per role, cloud APIs)
                                  jobs (publish, screenshots, mobile builds) ──> GitHub, Playwright
                                  storage: shared volume, or S3-compatible object store
                                  redis (wake signals, rate limits)
                                  backup (nightly pg_dump, retention)
```

## Services

| Service | Responsibility | State |
|---|---|---|
| `api` | Auth, RBAC, projects, requirements, planning, approvals, integrations, admin, audit; runs migrations and seed on start | Stateless |
| `worker` (`ASF_WORKER_ROLES=tasks`) | Claims ready tasks with leases, runs agents through the model gateway, scanners and gates | Stateless |
| `jobs` (`ASF_WORKER_ROLES=jobs`) | Background jobs: GitHub publishing, screenshots, mobile builds and watching their runs, deployment health checks | Stateless |
| `ollama` | Local open-weight models; one shared server or one per role (`ASF_LOCAL_MODEL_URL_CODE/REVIEW/GENERAL`) | `ollama` volume |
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

## Portability (lift and shift)

Every service reads its configuration from the environment, and the only shared state is PostgreSQL, Redis and file storage:

| Shared dependency | How to move it |
|---|---|
| PostgreSQL | `ASF_DATABASE_URL` points to any PostgreSQL 16 server (managed or self-hosted). Restore from the nightly `pg_dump`. |
| Redis | `ASF_REDIS_URL`. It holds only wake-up signals and rate-limit counters, so a fresh Redis is fine. |
| Files (workspaces, artifacts, mobile builds) | `ASF_STORAGE_BACKEND=local` needs the api, worker and jobs to share a volume. `ASF_STORAGE_BACKEND=s3` with `ASF_S3_*` uses any S3-compatible store (AWS S3, Cloudflare R2, MinIO, Wasabi, Backblaze), so each service can run anywhere. `python -m app.storage_migrate --verify` copies the local volume into the bucket. |
| Models | `ASF_LOCAL_MODEL_URL`, or one server per role, each falling back to it. |

Any number of `worker` and `jobs` replicas can run on any servers: work is claimed with row leases, so two replicas never
run the same task. The same images run under Docker Compose, Docker Swarm or Kubernetes, because nothing in them is
host-specific.

## Durability

Tasks are claimed with `SELECT … FOR UPDATE SKIP LOCKED` and a lease (`task_lease_seconds`). A heartbeat extends the lease; expired leases are reclaimed and retried up to `max_task_attempts`. Each step writes a `workflow_checkpoints` row so a run can be inspected and resumed after a crash or redeploy.

## Multi-tenancy

Every business row carries `tenant_id`. All lookups go through tenant-scoped helpers; cross-tenant access returns 404. Roles and permissions are seeded (10 roles, 15 permissions).
