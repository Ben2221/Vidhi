"""Runtime configuration, read from environment variables prefixed with VIDHI_."""

from __future__ import annotations

import secrets
import warnings
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VIDHI_", env_file=".env", extra="ignore")

    env: str = "dev"  # dev | test | prod
    database_url: str = "sqlite:///./data/vidhi.db"
    storage_dir: Path = Path("./data/objects")
    # Object storage backend: "local" (filesystem) or "s3" (AWS S3 / MinIO / any S3-compatible store).
    storage_backend: str = "local"
    s3_bucket: str = ""
    s3_prefix: str = ""
    s3_region: str | None = None
    s3_endpoint_url: str | None = None  # e.g. http://minio:9000
    s3_kms_key_id: str | None = None  # SSE-KMS key; when unset, SSE-S3 (AES256) is requested

    # Apply database migrations at startup. Set false when a separate job runs `alembic upgrade head`.
    auto_migrate: bool = True

    jwt_secret: str = ""
    jwt_ttl_minutes: int = 60 * 12  # longest a session can last
    session_idle_minutes: int = 120  # a session unused for this long ends
    signups_per_hour: int = Field(default=10, ge=1)  # new accounts from one network address
    # Encrypts authenticator secrets. Defaults to jwt_secret; set it so that secret can be rotated alone.
    data_key: str = ""
    # Seals the audit log. Defaults to data_key, then jwt_secret; set it, because a new key cannot check old seals.
    audit_key: str = ""
    # Every firm's owners and admins must use an authenticator app. Firms can also switch this on themselves.
    require_admin_mfa: bool = False

    # Outgoing e-mail: "none", "smtp", or "log" (development: writes messages, with their links, to the log).
    mail_backend: str = "none"
    mail_from: str = "Vidhi <no-reply@localhost>"
    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_security: str = "starttls"  # starttls | ssl | none
    smtp_username: str = ""
    smtp_password: str = ""
    # Address of the web application, used in e-mailed links.
    public_web_url: str = "http://localhost:3000"
    # Refuse everything except account pages until the address is confirmed. Needs outgoing e-mail.
    require_verified_email: bool = False

    # Comma-separated e-mails allowed to manage the shared public-law corpus and source registry.
    # Each account must also be confirmed once: python -m app.platform_admin grant <email>
    platform_admins: str = ""

    cors_origins: str = "http://localhost:3000"
    # Malware scanning of uploads before any parsing: "none" or "clamav" (clamd over TCP).
    malware_scanner: str = "none"
    clamav_host: str = "localhost"
    clamav_port: int = 3310
    clamav_timeout_seconds: float = 30.0
    # Failed ingestion retries wait base * 2^(attempt-1) seconds.
    ingestion_retry_base_seconds: int = 30

    # Shared state for several API instances (login throttling). Unset: kept in process.
    redis_url: str = ""
    # Bearer token Prometheus must send to read /metrics. Unset: /metrics is disabled.
    metrics_token: str = ""
    # The worker has no API. Set a port to let Prometheus read its metrics, with the same token.
    worker_metrics_port: int = 0
    log_format: str = "text"  # text | json

    # Public base URL of this API, used to build calendar subscription links.
    public_api_url: str = "http://localhost:8000/api"

    max_upload_mb: int = 50
    # Files are read in a separate process with these limits. Turn isolation off only for tests.
    parser_isolation: bool = True
    parser_timeout_seconds: int = 900  # keep below ingestion_stale_minutes
    parser_memory_mb: int = 2048  # Linux only
    max_document_pages: int = 3000
    # Tesseract language codes joined by "+". Codes that are not installed are skipped.
    ocr_languages: str = "eng+hin"
    # Run ingestion in-process after upload. Set false and run `python -m app.worker` separately.
    inline_worker: bool = True
    ingestion_max_attempts: int = 3
    # A document still "processing" after this long is assumed abandoned by a crashed worker.
    ingestion_stale_minutes: int = 30

    # AI provider: "anthropic" or "offline" (deterministic, extractive; no model calls).
    llm_provider: str = "anthropic"
    llm_model: str = "claude-opus-5-5"
    llm_effort: str = "high"
    # Server-side refusal fallback (beta). Disable if your platform does not support it.
    llm_fallbacks: bool = True
    # Limits on input plus output tokens. 0 means no limit. A firm's own limits can be set in its policy.
    ai_user_daily_tokens: int = 2_000_000
    ai_firm_monthly_tokens: int = 30_000_000

    # Background jobs (python -m app.worker).
    ai_workers: int = 2  # threads that run AI jobs in each worker process
    jobs_per_firm: int = 3  # jobs one firm may have running at the same time
    job_stale_minutes: int = 25  # longer than the slowest single model call, with its retries

    # Court data: "off", "ecourtsindia" (a paid private service, see ecourtsindia.py), or "file" for a JSON file from a source
    # you are permitted to use (format in courtwatch.py).
    court_source: str = "off"
    court_source_name: str = ""  # shown beside every date taken from it
    court_source_path: str = ""
    court_source_terms_reviewed_on: str = ""  # YYYY-MM-DD: when someone checked that this use is permitted
    court_source_max_age_hours: int = 36
    court_source_interval_hours: int | None = None  # 6 for a file; 24 for ecourtsindia, where every check costs credit
    ecourtsindia_api_key: str = Field(default="", repr=False)

    retrieval_top_k: int = 8
    # Extra model calls to widen or reorder search results: "off" or "model". Measure with app.evals.run first.
    query_expansion: str = "off"
    rerank: str = "off"

    @property
    def platform_admin_emails(self) -> set[str]:
        return {e.strip().lower() for e in self.platform_admins.split(",") if e.strip()}

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.mail_backend not in ("none", "smtp", "log"):
        raise RuntimeError("VIDHI_MAIL_BACKEND must be none, smtp or log")
    if s.env == "prod" and s.mail_backend == "log":
        raise RuntimeError("VIDHI_MAIL_BACKEND=log writes sign-in links to the log; use smtp or none in production")
    if s.require_verified_email and s.mail_backend == "none":
        raise RuntimeError("VIDHI_REQUIRE_VERIFIED_EMAIL needs VIDHI_MAIL_BACKEND")
    if "*" in s.cors_origin_list:
        raise RuntimeError("VIDHI_CORS_ORIGINS must name each web address. \"*\" would let any site act for a signed-in user")
    if s.env == "prod" and not s.public_api_url.startswith(("https://", "http://localhost")):
        warnings.warn("VIDHI_PUBLIC_API_URL is not https: the session cookie can be read on the network", stacklevel=2)
    if s.court_source not in ("off", "file", "ecourtsindia"):
        raise RuntimeError("VIDHI_COURT_SOURCE must be off, file or ecourtsindia")
    s.ecourtsindia_api_key = s.ecourtsindia_api_key.strip()
    if s.court_source == "ecourtsindia":
        if not (s.ecourtsindia_api_key and s.court_source_terms_reviewed_on):
            raise RuntimeError("VIDHI_COURT_SOURCE=ecourtsindia needs VIDHI_ECOURTSINDIA_API_KEY and VIDHI_COURT_SOURCE_TERMS_REVIEWED_ON "
                               "(the date its terms of use were checked)")
        s.court_source_name = s.court_source_name or "eCourtsIndia (private service)"
    if s.court_source_interval_hours is None:
        s.court_source_interval_hours = 24 if s.court_source == "ecourtsindia" else 6
    if s.court_source == "file" and not (s.court_source_name and s.court_source_path and s.court_source_terms_reviewed_on):
        raise RuntimeError("VIDHI_COURT_SOURCE needs VIDHI_COURT_SOURCE_NAME, _PATH and _TERMS_REVIEWED_ON (the date its terms of use were checked)")
    if not s.jwt_secret:
        if s.env == "prod":
            raise RuntimeError("VIDHI_JWT_SECRET must be set in production")
        warnings.warn("VIDHI_JWT_SECRET not set; using an ephemeral dev secret (tokens reset on restart)", stacklevel=2)
        s.jwt_secret = secrets.token_urlsafe(48)
    if s.storage_backend == "local":
        s.storage_dir.mkdir(parents=True, exist_ok=True)
    if s.database_url.startswith("sqlite:///./"):
        Path(s.database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    return s
