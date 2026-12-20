# Requirement status matrix

Status against ASF PRD v1.0 / spec v1.1. **Implemented** = working end to end with tests or live evidence. **Partial** = usable with stated limits. **Not started** = not in this release.

| PRD area | Capability | Status | Notes |
|---|---|---|---|
| A/B Intake | Create project from text, attach files (PDF, text) | Implemented | Uploads up to 25 MB; PDF text extraction |
| B | Requirement analysis, completeness score, gaps, assumptions, acceptance criteria | Implemented | Deterministic rules engine; LLM enrichment when a model is configured |
| B | Execution mode recommendation (single agent / agent team / programme) | Implemented | |
| C | Delivery types: new build, enhancement, defect fix | Implemented | Enhancement adds discovery + impact analysis; defect adds reproduce + fix. Both require a connected repository |
| C | Mobile apps (Android, iOS, Flutter, React Native) | Partial | Source code is generated, reviewed and delivered by PR; APK/IPA build, signing and store publishing are not automated |
| D Planning | Milestones, task DAG, dependencies, estimates, budget | Implemented | |
| D | Plan approval gate | Implemented | |
| E Agents | Capability registry (14 agents, 30 capabilities), team formation, versioned agents | Implemented | Orchestrator always assigned |
| E | Agent sessions, messages, live console | Implemented | |
| F Orchestration | Durable leases, retries, checkpoints, lease recovery, pause/resume/cancel, human intervention | Implemented | Tested incl. expired-lease recovery |
| F | Build → review → correct loop with defects and fix tasks | Implemented | Max 2 correction cycles (configurable) |
| G Code & repos | GitHub connect, repo discovery/import, publish to `asf/*` branch, open PR, read checks | Implemented | Mode A (PR-first). Requires the user's GitHub token |
| G | GitLab / Bitbucket / Azure DevOps | Not started | |
| H Quality | Static checks (Python/JSON/JS syntax), secret scan, SAST rules, dependency review | Implemented | |
| H | Executing generated test suites in an isolated sandbox | Not started | Evidence is static; UI states this explicitly |
| H | Visual evidence: real screenshots at desktop/tablet/mobile | Implemented | Playwright worker; URLs and generated wireframes |
| I Release | Release gates, release record, downloadable package with manifest, runbook | Implemented | |
| I | Customer approval for production | Implemented | |
| J Deployment | Deployment records, health verification of a deployed URL | Partial | ASF records and verifies; it does not provision infrastructure |
| J | Cloud provisioning adapters (AWS, Azure, GCP, OCI, Cloudflare, Hostinger) | Not started | Connections can be stored (encrypted); support status shown honestly in UI |
| K Security | Auth, MFA, lockout, RBAC, tenant isolation, encryption at rest, redaction, audit | Implemented | See SECURITY.md |
| K | Public self-service sign-up with trial limits, email verification, abuse and SSRF protection | Implemented | Email verification activates once SMTP is configured |
| K | SSO (SAML / OIDC), SCIM | Not started | |
| L Models | Provider-neutral gateway: Anthropic, OpenAI, Ollama, OpenAI-compatible; tenant BYOK; cost tracking | Implemented | |
| M Admin | Users, roles, organisation, usage & cost, audit log, tenants (platform admin) | Implemented | |
| M | Billing / invoicing integration | Not started | Usage and cost are recorded |
| N UX | Public home page, sign-up, email verification, terms and privacy pages, onboarding guide | Implemented | |
| N UX | Dashboard, projects, 9-tab project workspace, approvals, agents, integrations, admin, settings | Implemented | Navy/gold design system, responsive |
| N | Notifications (in-app) | Implemented | Email/Slack delivery not started |
| O Ops | Containers, CI, image publishing, TLS, backups, runbook, health/readiness | Implemented | Single node |
| O | High availability, metrics stack (Prometheus/Grafana), tracing | Not started | JSON logs with correlation ids are in place |
