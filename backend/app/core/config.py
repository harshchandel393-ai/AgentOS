from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "AgentOS"
    APP_VERSION: str = "0.1.0"
    ENVIRONMENT: str = "development"

    DATABASE_URL: str

    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    # Rotating refresh tokens (Blueprint §9, §11.1). The opaque token is
    # delivered only as an HttpOnly, SameSite=Strict cookie and stored
    # server-side as a SHA-256 hash.
    REFRESH_TOKEN_EXPIRE_DAYS: int = 14
    REFRESH_COOKIE_NAME: str = "agentos_refresh"
    REFRESH_COOKIE_PATH: str = "/api/v1/auth"

    # Maximum wall-clock time an in-process trusted tool handler may run
    # before the execution is marked failed. Bounds stuck RUNNING rows.
    HANDLER_TIMEOUT_SECONDS: float = 30.0

    # In-process request rate limiting. See README for the documented
    # single-process (non-distributed) limitation.
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_AUTH_MAX_REQUESTS: int = 10
    RATE_LIMIT_AUTH_WINDOW_SECONDS: int = 60
    RATE_LIMIT_EXECUTION_MAX_REQUESTS: int = 60
    RATE_LIMIT_EXECUTION_WINDOW_SECONDS: int = 60
    RATE_LIMIT_APPROVAL_MAX_REQUESTS: int = 60
    RATE_LIMIT_APPROVAL_WINDOW_SECONDS: int = 60

    # Automatic background recovery of executions stuck in ``running``.
    STALE_RECOVERY_ENABLED: bool = True
    STALE_RECOVERY_INTERVAL_SECONDS: int = 300
    STALE_RECOVERY_TIMEOUT_SECONDS: int = 900
    STALE_RECOVERY_BATCH: int = 100

    # Trusted tool handler execution backend: "in_process" (default) or
    # "subprocess". Process isolation is NOT a security sandbox; see README.
    WORKER_MODE: str = "in_process"
    # Module imported inside the worker process to register trusted handlers
    # before a task is dispatched. Empty disables the extra import.
    WORKER_HANDLERS_MODULE: str = ""
    # Per-task wall-clock timeout enforced by the worker dispatcher.
    WORKER_TIMEOUT_SECONDS: float = 30.0
    # Best-effort POSIX resource limits for the worker process. Ignored on
    # platforms that do not support setrlimit (for example Windows).
    WORKER_MEMORY_LIMIT_MB: int = 0
    WORKER_CPU_TIME_LIMIT_SECONDS: int = 0
    # Bounds for task/result transport payloads.
    WORKER_MAX_TASK_BYTES: int = 262_144
    WORKER_MAX_RESULT_BYTES: int = 262_144

    # ---- AI provider (agent runtime) ----
    # The provider used by the agent runtime. Only "gemini" ships as a real
    # adapter; tests inject a fake provider instead of configuring this.
    AI_PROVIDER: str = "gemini"
    # Provider credential. Loaded from the environment only; never persisted
    # in agent configuration or returned through any API.
    GEMINI_API_KEY: str = ""
    AI_MODEL: str = "gemini-2.0-flash"
    AI_TIMEOUT_SECONDS: float = 30.0
    # Number of retries for transient provider failures (timeouts, 429/5xx).
    AI_MAX_RETRIES: int = 2
    AI_RETRY_BACKOFF_SECONDS: float = 0.5
    AI_MAX_OUTPUT_TOKENS: int = 2048

    # ---- Agent runtime limits (per task) ----
    AGENT_MAX_ITERATIONS: int = 8
    AGENT_MAX_TOOL_CALLS: int = 12
    AGENT_MAX_TASK_DURATION_SECONDS: int = 120
    AGENT_MAX_MODEL_RESPONSE_BYTES: int = 32_768
    AGENT_MAX_CONTEXT_MESSAGES: int = 40
    AGENT_MAX_CONTEXT_BYTES: int = 65_536

    # ---- Built-in tool integrations ----
    # Web search is disabled until an endpoint and credential are configured.
    WEB_SEARCH_ENABLED: bool = False
    WEB_SEARCH_ENDPOINT: str = ""
    WEB_SEARCH_API_KEY: str = ""
    WEB_SEARCH_TIMEOUT_SECONDS: float = 10.0
    WEB_SEARCH_MAX_RESULTS: int = 5

    # Safe outbound HTTP tool. Private network access is denied by default.
    # The response body is also clamped to the platform's handler-output
    # bound, so values larger than 16 KiB have no additional effect.
    HTTP_TOOL_TIMEOUT_SECONDS: float = 10.0
    HTTP_TOOL_MAX_RESPONSE_BYTES: int = 16_384
    HTTP_TOOL_MAX_REDIRECTS: int = 3
    HTTP_TOOL_ALLOWED_SCHEMES: str = "https"
    HTTP_TOOL_ALLOW_PRIVATE_NETWORKS: bool = False

    # ---- Tenant isolation (PostgreSQL row-level security) ----
    # When enabled the application sets ``app.org_id`` for each transaction,
    # so the ``tenant_isolation`` row-level-security policies are enforced.
    # Production must additionally connect as the non-owner ``agentos_app``
    # role (set DATABASE_URL accordingly); the local owner role bypasses RLS.
    # Disabled by default so the owner-role development workflow is unchanged.
    RLS_ENABLED: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
