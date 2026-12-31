from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    dev_mode: bool = True
    require_auth: bool = True
    dry_run: bool = True
    mail_backend: str = "console"
    secret_key: str = "dev-secret-key-change-in-production"
    encryption_key: str = "ZmDqq7_ez06g7u8X0p-0u8nP9wL1g8W1h1z9g7f4b2s="

    database_url: str = "postgresql+asyncpg://jobpilot:jobpilot@localhost:5432/jobpilot"
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"

    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"
    s3_bucket_name: str = "jobpilot-files"
    s3_region: str = "us-east-1"

    llm_provider: str = "auto"
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_chat_model: str = ""
    llm_embedding_model: str = ""

    gemini_api_key: str = ""
    gemini_chat_model: str = "gemini-2.5-flash"
    gemini_embedding_model: str = "text-embedding-004"

    ollama_base_url: str = "http://localhost:11434"
    ollama_chat_model: str = "llama3.1"
    ollama_embedding_model: str = "nomic-embed-text"

    openai_api_key: str = ""
    openai_embedding_model: str = "text-embedding-3-small"
    openai_chat_model: str = "gpt-4o-mini"

    default_daily_apply_limit: int = 10
    embedding_dimensions: int = 1536

    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_email: str = "owner@jobpilot.local"
    smtp_use_tls: bool = True

    google_oauth_client_id: str = ""
    google_oauth_client_secret: str = ""
    google_oauth_redirect_uri: str = "http://localhost:8000/api/v1/auth/google/callback"
    frontend_url: str = "http://localhost:3000"

    adzuna_app_id: str = ""
    adzuna_app_key: str = ""

    # CAPTCHA human-in-the-loop handoff & verification (all timeouts bounded, never auto-solve)
    captcha_handoff_enabled: bool = True
    captcha_verification_timeout_seconds: float = Field(default=300.0, gt=1, le=1800)
    captcha_detection_poll_interval_seconds: float = Field(default=1.0, gt=0.05, le=30)
    captcha_max_active_sessions: int = Field(default=5, ge=1, le=50)
    captcha_screenshot_retention_seconds: float = Field(default=3600.0, gt=60)
    captcha_browser_session_timeout_seconds: float = Field(default=900.0, gt=1)
    captcha_notification_timeout_seconds: float = Field(default=10.0, gt=1, le=60)
    captcha_command_timeout_seconds: float = Field(default=5.0, gt=0.5, le=30)
    captcha_interaction_min_interval_seconds: float = Field(default=0.05, ge=0.01, le=5)
    captcha_screenshot_min_interval_seconds: float = Field(default=0.3, ge=0.05, le=30)
    captcha_max_verification_attempts: int = Field(default=20, ge=1, le=200)
    captcha_ws_frame_interval_seconds: float = Field(default=2.0, gt=0.2, le=30)
    captcha_resume_timeout_seconds: float = Field(default=90.0, gt=10, le=300)
    captcha_owner_heartbeat_timeout_seconds: float = Field(default=30.0, gt=1, le=600)
    captcha_relay_key_prefix: str = Field(default="jobpilot:captcha", min_length=3, max_length=80)


@lru_cache
def get_settings() -> Settings:
    return Settings()
