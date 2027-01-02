# Security and threat model

## Controls in place

| Area | Control |
|---|---|
| Authentication | Argon2id password hashes; JWT (HS256) in an `HttpOnly`, `Secure`, `SameSite=Lax` cookie; token-version revocation on password change and admin deactivation |
| MFA | TOTP (RFC 6238) enrolment, verification and disable with password re-check |
| Brute force | Account lockout after 5 failures for 15 minutes; per-IP rate limits on auth (20/min) and API (600/min) |
| Authorisation | RBAC with 10 roles and 15 permissions enforced on every route; tenant scoping on every query (cross-tenant returns 404) |
| Secrets at rest | Model keys, GitHub tokens and cloud credentials encrypted with Fernet (`ASF_ENCRYPTION_KEY`); never returned by the API |
| Secrets in logs | Structured JSON logs and audit events pass through redaction of keys, tokens, passwords and bearer strings |
| Transport | TLS via Traefik + Let's Encrypt; HTTP redirected to HTTPS; HSTS, `X-Frame-Options: DENY`, `nosniff`, strict referrer policy |
| Generated code | Never executed on the host. Static analysis only: syntax parse, secret scan, SAST rules, dependency review |
| Source control | ASF writes only to `asf/*` branches and opens pull requests; protected branches are never written directly |
| Governance | Approval gates for plan, release and production; release gates require recorded evidence; full audit trail |
| Public sign-up | Trial organisations with project/member caps, own model key only, per-IP daily sign-up limit, honeypot, optional email verification (single-purpose signed links that can never act as a session) |
| SSRF | URLs that users supply (health checks, screenshots, custom model endpoints) must resolve to public addresses for trial organisations. Health checks don't follow redirects, and the browser aborts sub-requests to private, loopback, link-local or metadata addresses |
| Idempotency | `Idempotency-Key` honoured on project creation |
| Containers | Non-root users (uid 10001); no host ports published; per-project network; log rotation |
| Supply chain | CI runs `pip-audit` and Trivy image scans (reported, non-blocking for now) |

## Threat model (STRIDE summary)

| Threat | Example | Mitigation |
|---|---|---|
| Spoofing | Credential stuffing | Argon2, lockout, rate limits, MFA |
| Tampering | Agent output altering protected branches | Branch allow-list `asf/*`, PR-first, review gates |
| Repudiation | "Who approved this release?" | Immutable audit events with actor, IP, correlation id |
| Information disclosure | Tenant A reads tenant B project | Tenant-scoped lookups, 404 on mismatch, tests cover it |
| Information disclosure | Model key leaked in logs | Encryption at rest, redaction, keys never serialised |
| Denial of service | Runaway agent loops | Budgets per project, max attempts, max correction cycles, lease timeouts |
| Elevation of privilege | Read-only user starts execution | Permission checks per route, tests cover it |
| Server-side request forgery | Trial user points a "health check" at `http://169.254.169.254` or the database | Address resolution check, no redirect following, browser request interception |
| Sign-up abuse | Scripted mass registrations | Per-IP daily limit, honeypot, auth rate limit, email verification when SMTP is configured |
| Prompt injection | Requirement text instructs agent to exfiltrate secrets | Agents have no credentials in prompts; output goes through scanners and human review before merge |

## Known gaps (tracked)

- Single-node deployment; no HA database yet.
- SSO (SAML/OIDC) not yet implemented.
- Container sandbox for running generated tests is not enabled; ASF reports static evidence only and says so.
- Off-host backup copy is manual (see runbook).

## Reporting

Report vulnerabilities privately to the repository owner; do not open public issues.

## App previews

Generated code is untrusted. Previews run it in containers with all Linux capabilities dropped, `no-new-privileges`,
memory, CPU and process limits, no host folders, and no platform secrets (every secret-looking setting gets a fresh
random value). While running, the app and its database sit on an internal Docker network with no route to the
internet, to the platform's `asf-net` network or to other previews; only the preview gateway is attached to it. The
build step has internet access (to download packages) for at most 15 minutes. The runner, which controls Docker, is not
exposed publicly and acts only on requests carrying the platform's HMAC signature for a live preview. All previews share
the origin `preview.intelliaadhi.io`, separate from the platform's own host, so they never receive platform cookies;
anyone with a preview link can open that preview until it expires.
