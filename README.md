# Autonomous Solutions Factory (ASF)

ASF turns a business requirement into a governed delivery: it analyses the requirement, plans milestones and a task graph, forms a team of specialist agents, runs a build → review → correct loop, gates the release on evidence, and publishes code to GitHub as pull requests.

Production: **https://intelliaadhi.io**

## What is in the box

| Layer | Technology |
|---|---|
| Web app | Next.js 16 (React 19, TypeScript), standalone server |
| API | FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16 |
| Orchestration | Durable PostgreSQL task leases (`FOR UPDATE SKIP LOCKED`), checkpoints, retries, lease recovery |
| Worker | Agent runtime + Playwright/Chromium for real visual evidence |
| Signals / rate limits | Redis 7 |
| Models | Provider-neutral gateway: Anthropic (default `claude-opus-5-5`), OpenAI, Ollama, OpenAI-compatible; per-tenant keys |
| Source control | GitHub REST (repo discovery, `asf/*` branches, pull requests, check status) |
| Edge | Traefik with Let's Encrypt TLS |

## Run locally

```bash
cp .env.example .env            # set ASF_BOOTSTRAP_PASSWORD at least
docker compose up --build       # http://localhost:3000
```

Without Docker: run Postgres and Redis, then

```bash
cd backend && pip install -r requirements-dev.txt && alembic upgrade head && python -m app.seed
uvicorn app.main:app --reload            # API on :8000, docs at /api/v1/docs
python -m app.worker                     # in another shell
cd ../frontend && npm ci && npm run dev  # web on :3000
```

## Tests

```bash
cd backend && pytest        # security, tenancy, RBAC, MFA, full delivery flow, lease recovery
cd frontend && npx tsc --noEmit && npm run build
```

CI (`.github/workflows/ci.yml`) runs lint, tests, type checks and builds, then publishes images to `ghcr.io/aadhim-lab/aadhi-platform-v2/{api,worker,web}`.

## After first login

1. Change the bootstrap password and turn on MFA (Settings).
2. Integrations → AI model providers: add a model API key (Anthropic recommended). Without one, agent tasks stop with a clear "no model configured" message; nothing is simulated.
3. Integrations → GitHub: add a fine-grained token with Contents and Pull requests read/write on the repositories ASF may touch.

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Operations runbook](docs/RUNBOOK.md) (deploy, backup, restore, rollback)
- [Security and threat model](docs/SECURITY.md)
- [Requirement status matrix](docs/REQUIREMENTS_STATUS.md)
- [Architecture decision records](docs/adr/)
