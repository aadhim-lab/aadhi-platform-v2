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

## Who can use it

- **Public sign-up:** anyone can create a free trial organisation at `/signup` (up to 3 projects and 5 members). Trial organisations bring their own AI model key, so model usage is billed by their provider, not the platform.
- **Managed organisations:** the platform owner creates organisations under Administration → Tenants and sends the owner a one-time password. These can use the platform's default model key and private network targets.
- **Team members:** an organisation owner adds people under Administration → Users and chooses their role.

The public home page (`/`) explains what ASF does, how it works, who it is for, and answers common questions. Terms of use and the privacy notice are at `/terms` and `/privacy`.

## What it can deliver

| Request | What ASF plans and does |
|---|---|
| New web product | Requirements, architecture, UX wireframes, database, API, web app, review → fix loop, QA, security, deployment manifests, docs, release package |
| Android / iPhone app | A Flutter app plus an admin web app and a public website with store badges. Test APKs and iPhone simulator builds are built on your GitHub and can be downloaded or emailed to testers. Approved releases go to Google Play and TestFlight with your own store accounts ([guide](docs/MOBILE_AND_INTEGRATIONS.md)) |
| AI, payments, integrations | Adds AI, payment (hosted checkout, no card storage) and integration tasks when the requirement asks for them. Connect your own external database, OneDrive / SharePoint Excel, Google Sheets or document extraction in the project's Connections tab; credentials are never shown to the agents |
| API-only service | Backend, database and API without UI tasks |
| Enhancement | Needs a connected GitHub repository: discovery of the existing code, impact analysis, change, PR to an `asf/*` branch |
| Defect fix | Needs a connected repository: reproduce, root cause, minimal fix, review, PR |
| Requirement documents | Upload PDF, DOCX, PPTX, XLSX, TXT or Markdown; text is extracted and analysed |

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
cd backend && pytest        # 53 tests
cd frontend && npx tsc --noEmit && npm run build
```

The backend suite covers security, tenancy, RBAC, MFA, sign-up, trial limits, SSRF protection, and a turnaround matrix that runs every delivery type end to end. The matrix uses two stand-ins, both reached over real HTTP through the production adapters:

- a deterministic model stub, in place of the AI model;
- an in-memory GitHub REST fake, in place of GitHub.

The matrix covers:

- a web portal;
- an Android/iOS Flutter app;
- AI with payments and integrations;
- an API-only service;
- an enhancement and a defect fix on a GitHub repository, with a PR to an `asf/*` branch while the protected branch stays untouched;
- uploaded TXT, Markdown and DOCX requirements;
- vague and programme-sized requirements;
- scope rejection and re-planning;
- pause, resume, retry and cancel;
- deployment approval with a health check and rollback.

CI (`.github/workflows/ci.yml`) runs lint, tests, type checks and builds, then publishes images to `ghcr.io/aadhim-lab/aadhi-platform-v2/{api,worker,web}`.

## After first login

1. Change the bootstrap password and turn on MFA (Settings). New organisations see a "Getting started" guide on their dashboard.
2. Integrations → AI model providers: add a model API key (Anthropic recommended). Without one, agent tasks stop with a clear "no model configured" message; nothing is simulated.
3. Integrations → GitHub: add a fine-grained token with Contents and Pull requests read/write on the repositories ASF may touch.

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Operations runbook](docs/RUNBOOK.md) (deploy, backup, restore, rollback)
- [Security and threat model](docs/SECURITY.md)
- [Requirement status matrix](docs/REQUIREMENTS_STATUS.md)
- [Mobile apps, store publishing and customer systems](docs/MOBILE_AND_INTEGRATIONS.md)
- [Architecture decision records](docs/adr/)
