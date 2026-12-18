"""Application configuration loaded from environment variables and .env."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Single source of truth for runtime configuration.

    Every value can be overridden with an environment variable of the same
    name (case-insensitive) or via a local ``.env`` file. Keeping settings in
    one typed object means the rest of the code never reads ``os.environ``
    directly, which makes testing and configuration changes predictable.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "Prewise AI Lead Automation"
    app_version: str = "1.0.0"
    app_env: str = "development"
    log_level: str = "INFO"

    # Database
    database_url: str = "sqlite:///./data/leads.db"
    failed_events_fallback_path: str = "data/failed_events.jsonl"

    # LLM integration
    llm_mode: Literal["mock", "live"] = "mock"
    llm_api_key: str | None = None
    llm_base_url: str = "https://integrate.api.nvidia.com/v1"
    llm_model: str = "meta/llama-3.1-8b-instruct"
    llm_temperature: float = 0.0
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    llm_retry_backoff_seconds: float = 0.5
    llm_json_mode: bool = True
    prompt_version: str = "v2_guarded"
    llm_input_cost_per_1m_tokens: float = 0.0
    llm_output_cost_per_1m_tokens: float = 0.0

    # Business rules
    hot_threshold: int = Field(default=70, ge=1, le=100)
    warm_threshold: int = Field(default=40, ge=0, le=99)
    confidence_review_threshold: float = Field(default=0.55, ge=0.0, le=1.0)
    max_messages_per_lead: int = Field(default=2, ge=0, le=20)

    # Reliability simulation
    simulate_delivery_failure: bool = False

    # CORS
    cors_origins: str = "*"

    @property
    def is_live_llm(self) -> bool:
        return self.llm_mode == "live"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings instance.

    Tests and the evaluation harness call ``get_settings.cache_clear()`` after
    changing environment variables so that the new values are picked up.
    """
    return Settings()
