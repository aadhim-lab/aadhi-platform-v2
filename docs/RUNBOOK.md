# Operations runbook

## Production topology

- Host: Hostinger VPS `srv1148803` (72.61.64.66), Ubuntu 24.04 with Docker and Traefik.
- Docker Manager project **`asf`**, network `asf-net`, compose file `deploy/docker-compose.prod.yml`.
- Traefik (project `traefik`, shared) terminates TLS with Let's Encrypt for `intelliaadhi.io` and `www.intelliaadhi.io`. ASF publishes no host ports.
- Other projects on the host are untouched; ASF uses its own network and volumes.
- DNS: `A @ → 72.61.64.66`, `CNAME www → intelliaadhi.io`.

## Moving a service to another server

Moves can be done without downtime:

1. **Files first.** Create a bucket and set `ASF_STORAGE_BACKEND=s3` with the `ASF_S3_*` settings. Run
   `docker compose run --rm api python -m app.storage_migrate --verify` while the old setting is still live. Then redeploy:
   the api, worker and jobs read from the bucket from then on. Local files are kept, so switching back is safe.
2. **Workers.** Start `worker` or `jobs` containers on the new server, with the same environment, a reachable
   `ASF_DATABASE_URL` and `ASF_REDIS_URL` over a private network or VPN, and no published ports. When they show up in
   the logs (`worker.started`), stop the old ones. Running tasks are recovered through their leases.
3. **Models.** Point `ASF_LOCAL_MODEL_URL` (or `ASF_LOCAL_MODEL_URL_CODE/REVIEW/GENERAL`) at the new Ollama server's
   private address. **Integrations → AI models** shows whether each one is reachable.
4. **api / web.** Run them behind any TLS proxy that sends `/api` to `api:8000` and everything else to `web:3000`.

## Configuration

All secrets are passed as environment variables to the Docker Manager project (see `.env.example`). Nothing secret is stored in the repository. Rotating `ASF_SECRET_KEY` signs everyone out. **Never rotate `ASF_ENCRYPTION_KEY` without re-encrypting stored credentials**: integrations would have to be re-entered.

## Public sign-up and email

- `ASF_ALLOW_SIGNUP=true` opens `/signup`. Each sign-up creates a **trial** organisation:
  - 3 projects and 5 members (`ASF_TRIAL_MAX_PROJECTS`, `ASF_TRIAL_MAX_USERS`);
  - its own model key only;
  - no private-network targets.
- Abuse controls:
  - 5 sign-ups per IP per day (`ASF_SIGNUP_PER_IP_PER_DAY`);
  - a honeypot field;
  - the general auth rate limit.
- Email verification follows `ASF_SIGNUP_EMAIL_VERIFICATION`:
  - `auto` (default) verifies when SMTP is configured, and signs users in straight away when it isn't;
  - `required` refuses sign-up until SMTP works;
  - `off` never verifies.
- Quote requests (customers see no price amounts; `ASF_SHOW_PRICES_TO_CUSTOMERS=true` shows them again) go to platform owners in the app and by email to `ASF_QUOTE_INBOX` (default `admin@intelliaadhi.io`). The website form at `/quote` posts to `/api/v1/public/quotes`: hidden honeypot field, 3 requests an hour per address or network.
- SMTP: set `ASF_SMTP_HOST`, `ASF_SMTP_PORT` (587 STARTTLS or 465 TLS), `ASF_SMTP_USERNAME`, `ASF_SMTP_PASSWORD` and `ASF_SMTP_FROM`, then update the `asf` project. The From domain needs SPF/DKIM records at the mail provider. Production uses Hostinger Business Email: host `smtp.hostinger.com`, port `465`, the mailbox address as username, and `ASF_SMTP_FROM=ASF <admin@intelliaadhi.io>`. The `intelliaadhi.io` zone already has Hostinger MX, SPF (`include:_spf.mail.hostinger.com`), DKIM (`hostingermail-a/b/c`) and DMARC records. If the mailbox password changes, update `ASF_SMTP_PASSWORD` in the project environment and redeploy; a failed send is logged as `mail.failed` by `asf.mail`.
- To upgrade a trial organisation, a platform owner sets its plan in Administration → Tenants (or `update tenants set plan='enterprise' where slug='...'`).

## Deploy / upgrade

1. Merge to the branch the image tag tracks; CI builds and pushes `api`, `worker`, `web` images (tags: branch name, `sha-<commit>`, `latest` on main).
2. In Docker Manager, update project `asf` (or redeploy the compose with `ASF_IMAGE_TAG=sha-<commit>` to pin).
3. The `api` container runs `alembic upgrade head` before serving. Watch `api` logs for `Running upgrade` and the health check turning healthy.
4. Verify: `curl -fsS https://intelliaadhi.io/api/v1/readyz` returns HTTP 200 with `"status":"ok"`; sign in; open a project.

## Rollback

- Application: redeploy with the previous `ASF_IMAGE_TAG=sha-<previous commit>`.
- Migrations are forward-only in production. If a release must be reverted after a migration, restore the pre-deploy backup (below) and redeploy the previous tag.

## Backup

The `backup` service writes `/backups/asf-YYYYmmdd-HHMMSS.dump` (custom format) daily and deletes dumps older than `BACKUP_RETENTION_DAYS`. Take an on-demand backup before risky changes:

```bash
docker exec asf-backup-1 sh -c 'pg_dump -Fc -f /backups/asf-manual-$(date +%s).dump && ls -l /backups'
```

Copy dumps off the host regularly (e.g. `docker cp asf-backup-1:/backups ./asf-backups`), because a volume on the same VPS does not protect against host loss.

## Restore

```bash
docker stop asf-api-1 asf-worker-1
docker exec -it asf-backup-1 sh -c 'pg_restore --clean --if-exists -d asf /backups/<file>.dump'
docker start asf-api-1 asf-worker-1
```

Artifacts (`artifacts` volume) hold generated files and screenshots; back them up with `docker run --rm -v asf_artifacts:/a -v $PWD:/o alpine tar czf /o/artifacts.tgz -C /a .`.

## Health and diagnosis

| Check | Where |
|---|---|
| Liveness | `GET /api/v1/healthz` (container health check) |
| Readiness (DB + Redis) | `GET /api/v1/readyz` |
| Logs | JSON lines on stdout; `docker logs asf-api-1` / `asf-worker-1` |
| Stuck tasks | Leases expire after 30 min and are reclaimed automatically; Workspace → task → Retry |
| Audit trail | Admin → Audit |

## Incidents

- **Model provider outage**: tasks block with the provider error; retry from the task once the provider recovers, or switch provider in Integrations.
- **Worker crash**: restart policy brings it back; in-flight tasks are reclaimed after lease expiry.
- **Certificate issues**: check `traefik` logs; DNS must point at 72.61.64.66 and ports 80/443 must be reachable.

## Local open-weight models (Ollama)

The production stack runs its own `ollama` service on the private `asf-net` network (separate from any other Ollama on the host) and an `ollama-pull` one-shot that downloads the configured models into the `ollama` volume on each deploy.

| Role | Default model | Used for |
|---|---|---|
| code | `qwen3-coder:30b` (MoE, ~3B active, 19 GB) | development, fixes, QA tests |
| review | `devstral-small-2:24b` (15 GB) | code review and security review, on a different model family from the developer |
| general | `qwen3:14b` (9 GB) | requirement analysis, architecture, documentation |

Routing is local-first: each agent call tries the role's local model; if it is unreachable, not installed, runs out of tokens or returns output that is not valid JSON, the model is asked once more to repair its answer, and only then does the call fall back: the organisation's own key, else the platform primary (`ASF_MODEL_PROVIDER`, Anthropic), then OpenAI (`ASF_OPENAI_API_KEY`), then DeepSeek (`ASF_DEEPSEEK_API_KEY`). Trial organisations never reach the paid platform keys. Local calls may run up to 60 minutes (`ASF_LOCAL_MODEL_TIMEOUT_SECONDS`). On start, the worker logs `model.check` for each platform provider (ok or the error, never the key). Fallbacks are written to the task's agent log ("Model attempt failed, trying next: ...").

The host has 8 vCPUs, 32 GB RAM and no GPU, so `OLLAMA_MAX_LOADED_MODELS=1` and the container is capped at 24 GB (`ASF_OLLAMA_MEM`). Expect roughly 5-15 tokens/s on CPU: a large build task can take tens of minutes. Change models with `ASF_LOCAL_MODEL_CODE|REVIEW|GENERAL` and redeploy; set `ASF_LOCAL_MODEL_URL=` (empty) to turn local models off.

Check pulls: Docker Manager → `asf` → logs for `ollama-pull` ("pulls done", or "FAILED <model>").

Measured on this host (8 vCPU, no GPU): qwen3-coder 30B decodes ~6 tokens/s with a 5k-token prompt but ~1 token/s with a 20k-token prompt. Local prompts are therefore capped (`ASF_LOCAL_MODEL_CONTEXT=16384`, `ASF_LOCAL_FILE_BUDGET_CHARS=24000`): correction steps see the flagged files first, and prompts that still do not fit go to the next provider. A GPU host can raise both.

**Host CPU throttling.** Hostinger limits a VPS whose CPU stays busy for hours (fair use). On 20 Dec 2026 the limit was applied after about four hours of local inference at ~95% CPU: the VPS was capped at 30% and qwen3-coder dropped to ~1.7 tokens/s, which slowed the whole site. Two controls keep this in check:

- `ASF_OLLAMA_CPUS` (default 4) caps the Ollama container so the API, web and database always keep headroom.
- `ASF_LOCAL_MODEL_ROLES` (default `code,review,general`) lists the roles that try the local model first. Removing `code` (for example `review,general`) sends long code generation to the cloud chain first and keeps the local model as fallback; trial organisations, which never use the paid keys, still run on the local model.

The limit lifts automatically once usage stays low for a while; hPanel's "Remove limitations" works once every 7 days. Sustained all-local generation needs a GPU host (set `ASF_LOCAL_MODEL_URL` to it).

## App previews (`asf-preview` project)

Users press **Preview** on a project's Delivery tab to run the generated app at a temporary link before anything is
pushed to GitHub. The platform works out how to run the app (front end, server, start command, database), packs the
workspace and sends it to the preview runner.

- Docker project **`asf-preview`** on vps5, compose file `deploy/docker-compose.preview.yml`, joined to `asf-net`.
  - `asf-preview-runner` builds and runs previews. It holds the Docker socket, is reachable only on `asf-net`, and acts
    only on requests the platform signed (it checks each new signature with `POST /api/v1/previews/verify`).
  - `asf-preview-gateway` (nginx) serves `https://preview.intelliaadhi.io` through Traefik. A link
    `/__open/<key>` sets a cookie that selects the preview.
- DNS: `preview.intelliaadhi.io` A record → 72.61.64.66.
- Each preview: a build container (internet on, 2 GB / 1.5 CPU, 15 min limit), then the app (768 MB / 1 CPU) and any
  throwaway database (PostgreSQL, MySQL, MongoDB or Redis, kept in memory) on their own internal network with **no
  internet access**. At most `ASF_PREVIEW_MAX_ACTIVE` (2) previews run at once; one per project. Everything is removed
  after 24 hours or when stopped.
- Platform settings: `ASF_PREVIEW_RUNNER_URL` (default `http://asf-preview-runner:8090`; empty turns previews off),
  `ASF_PREVIEW_PUBLIC_URL` (default `https://preview.intelliaadhi.io`), optional shared `ASF_PREVIEW_RUNNER_TOKEN`
  (set the same value on the runner to use a token instead of signatures).
- Inspect: `docker ps --filter label=asf.preview`. Remove everything: `docker compose -p asf-preview down`, then
  `docker rm -f $(docker ps -aq --filter label=asf.preview)`, `docker network prune -f --filter label=asf.preview` and
  `docker volume prune -f --filter label=asf.preview`.
- Move to another server: run the same compose there with an `asf-net`-reachable `ASF_PLATFORM_URL`, point the
  `preview` DNS record at it and set `ASF_PREVIEW_RUNNER_URL` on the platform.
