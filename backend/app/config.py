from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. Every secret comes from the environment, never from source."""

    model_config = SettingsConfigDict(env_prefix="ASF_", env_file=".env", extra="ignore")

    env: str = "development"
    app_name: str = "Autonomous Solutions Factory"
    public_url: str = "http://localhost:3000"
    database_url: str = "postgresql+psycopg://asf:asf@localhost:5432/asf"
    redis_url: str = "redis://localhost:6379/0"

    # Security
    secret_key: str = Field(default="dev-only-change-me-dev-only-change-me", min_length=32)
    encryption_key: str = ""  # Fernet key for credentials at rest; derived from secret_key when empty
    access_token_minutes: int = 60 * 8
    cookie_secure: bool = False
    allow_signup: bool = False
    # Self-service sign-up. "auto" verifies email whenever SMTP is configured; "required" refuses sign-up without SMTP.
    signup_email_verification: str = "auto"  # auto | required | off
    signup_per_ip_per_day: int = 5
    trial_max_projects: int = 3
    trial_monthly_budget_usd: float = 25.0
    trial_max_users: int = 5

    # Allow user-supplied URLs (health checks, screenshots, custom model endpoints) to reach private networks
    # for every organisation. When false, only platform-managed (non-trial) organisations may do so.
    allow_private_targets: bool = False

    # App previews: the platform sends the workspace to a preview runner, which runs it in capped containers and
    # serves it at preview_public_url. Empty runner URL turns previews off.
    preview_runner_url: str = "http://asf-preview-runner:8090"
    preview_runner_token: str = ""  # optional; without it each request carries a per-preview signature
    preview_public_url: str = "https://preview.intelliaadhi.io"
    preview_max_bundle_mb: int = 60
    # QA starts the generated server in the preview sandbox and signs up a test user; this long at most.
    run_check_enabled: bool = True
    run_check_timeout_seconds: int = 900
    # Where "Request a quote" messages are emailed, in addition to the platform team's in-app notifications.
    # Comma-separated. Empty: only platform owners and super administrators are emailed.
    quote_inbox: str = "admin@intelliaadhi.io"
    # Customers (tenant users) see no price amounts; set true to show them again.
    show_prices_to_customers: bool = False

    # Outbound email (verification, password reset). Any SMTP provider works.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    cors_origins: str = ""

    # Bootstrap platform owner (only used when no users exist)
    bootstrap_email: str = ""
    bootstrap_password: str = ""
    bootstrap_org: str = "Aadhi"

    # Model gateway (platform default; tenants may bring their own key)
    model_provider: str = "none"  # none | anthropic | openai | ollama
    model_name: str = ""
    model_api_key: str = ""
    model_base_url: str = ""

    # Local open-weight models served by Ollama. When local_model_url is set, every agent call tries the
    # local model for its role first and falls back to the tenant's key, then the platform key.
    local_model_url: str = ""  # e.g. http://ollama:11434
    # Optional server per role, so models can run on different machines; each falls back to local_model_url.
    local_model_url_code: str = ""
    local_model_url_review: str = ""
    local_model_url_general: str = ""
    # Optional Ollama num_thread, matched to each server's CPU cap (0 = Ollama default). The role settings apply
    # only to that role's own server; local_model_threads applies to the shared server.
    local_model_threads: int = 0
    local_model_threads_code: int = 0
    local_model_threads_review: int = 0
    local_model_threads_general: int = 0
    local_model_code: str = "qwen3-coder:30b"  # develop, fix, QA tests
    local_model_review: str = "devstral-small-2:24b"  # independent review / security (different model family)
    local_model_general: str = "qwen3:14b"  # requirement analysis, architecture, documentation
    local_model_context: int = 16384  # CPU decoding slows sharply with long contexts
    local_model_timeout_seconds: int = 3600
    local_file_budget_chars: int = 24000  # workspace text per prompt when local models are on (~8k tokens)
    # Roles that try the local model first. Roles left out go to the cloud chain first and use the local
    # model only as a fallback (or as the only model for trial orgs). Shared CPU hosts throttle sustained
    # inference, so heavy code generation can be moved to the cloud chain here.
    local_model_roles: str = "code,review,general"
    local_fix_batch: int = 2  # review/QA findings per corrective task when local models are on
    # On local models a build step plans its files first and then writes them a few at a time, each call with a
    # fresh output budget, instead of fitting a whole app into one ~6k-token answer.
    local_staged_develop: bool = True
    local_staged_files_per_call: int = 3
    local_staged_max_files: int = 18
    local_staged_file_budget_chars: int = 15000  # workspace text per staged call, leaving room for the answer
    local_staged_written_budget_chars: int = 6000  # this step's own earlier files shown in each later call
    local_staged_max_rewrite_chars: int = 9000  # existing files larger than this are not rewritten whole by a local model
    local_model_attempts: int = 2  # local tries (second one asks the model to repair its output) before any fallback

    # Extra platform fallbacks, tried in this order after the primary platform provider (never for trial orgs)
    openai_api_key: str = ""
    openai_model: str = "gpt-4.1"
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = "https://api.deepseek.com/v1"

    # Execution limits
    worker_roles: str = "tasks,jobs"  # a worker can run agent tasks, background jobs, or both
    task_lease_seconds: int = 1800
    max_task_attempts: int = 3
    max_correction_cycles: int = 2
    # extra fix-and-re-check rounds a person can start after the release gates blocked a delivery
    max_improve_rounds: int = 3
    sandbox_timeout_seconds: int = 120
    artifact_dir: str = "/data/artifacts"
    # Storage for workspaces and artifacts: "local" (the volume above, shared by api and worker) or "s3" (any
    # S3-compatible object store, so api and worker can run on different servers).
    storage_backend: str = "local"
    s3_bucket: str = ""
    s3_prefix: str = ""
    s3_endpoint_url: str = ""  # empty for AWS; e.g. https://<account>.r2.cloudflarestorage.com or http://minio:9000
    s3_region: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_server_side_encryption: bool = True
    max_upload_mb: int = 25

    # Rate limits (requests per minute per IP)
    rate_limit_auth: int = 20
    rate_limit_api: int = 600

    def local_url(self, role: str) -> str:
        """The Ollama server for a model role: its own URL if set, else the shared one."""
        return {"code": self.local_model_url_code, "review": self.local_model_url_review,
                "general": self.local_model_url_general}.get(role, "") or self.local_model_url

    def local_threads(self, role: str) -> int:
        return {"code": self.local_model_threads_code, "review": self.local_model_threads_review,
                "general": self.local_model_threads_general}.get(role, 0)

    @property
    def local_models_enabled(self) -> bool:
        return any(self.local_url(r) for r in ("code", "review", "general"))

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

    @property
    def verify_signup_email(self) -> bool:
        mode = self.signup_email_verification
        return mode == "required" or (mode == "auto" and self.smtp_configured)

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.is_production and s.secret_key.startswith("dev-only"):
        raise RuntimeError("ASF_SECRET_KEY must be set in production")
    return s
