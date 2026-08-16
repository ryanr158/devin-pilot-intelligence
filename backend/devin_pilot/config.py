"""Application configuration.

All tunables live here so that analysis behaviour is explicit and reproducible.
Nothing is hardcoded in the analysis modules, and no credentials are ever stored:
the GitHub token is read from the environment only.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DATA_DIR = Path.home() / ".devin-pilot"


class IngestionSettings(BaseSettings):
    """Limits applied while collecting data from a source."""

    model_config = SettingsConfigDict(env_prefix="DEVIN_PILOT_INGEST_", extra="ignore")

    lookback_days: int = Field(default=365, ge=30, le=1825)
    max_repositories: int = Field(default=25, ge=1, le=500)
    max_pull_requests_per_repository: int = Field(default=300, ge=10, le=5000)
    max_issues_per_repository: int = Field(default=300, ge=0, le=5000)
    include_archived: bool = False
    include_forks: bool = False
    include_bot_pull_requests: bool = Field(
        default=True,
        description=(
            "Bot PRs (Dependabot/Renovate) are strong evidence that a class of work is "
            "already mechanical, so they are collected but flagged and down-weighted."
        ),
    )
    fetch_file_details: bool = Field(
        default=True,
        description="Fetch per-PR file lists. Costs one extra API call per PR.",
    )


class AnalysisSettings(BaseSettings):
    """Knobs for mining, clustering, scoring and ranking."""

    model_config = SettingsConfigDict(env_prefix="DEVIN_PILOT_ANALYSIS_", extra="ignore")

    min_tasks_per_pattern: int = Field(default=5, ge=2, le=100)
    max_patterns: int = Field(default=60, ge=4, le=200)
    max_patterns_per_category: int = Field(
        default=8,
        ge=1,
        le=25,
        description="Sub-patterns kept per seed category; the rest are pooled as mixed work.",
    )
    cluster_similarity_threshold: float = Field(
        default=0.15,
        ge=0.05,
        le=0.95,
        description=(
            "Minimum mean cosine similarity for tasks to share a pattern. Raising it "
            "produces narrower, more literal patterns and more unclustered work."
        ),
    )
    min_suitability_for_pilot: float = Field(default=60.0, ge=0.0, le=100.0)
    human_led_suitability_ceiling: float = Field(default=45.0, ge=0.0, le=100.0)
    high_confidence_min_tasks: int = Field(default=20, ge=3, le=500)
    exclude_bot_authored_from_effort: bool = Field(
        default=True,
        description="Bot-authored PRs cost humans review time only; excluded from effort totals.",
    )
    hours_per_review_cycle: float = Field(default=0.5, ge=0.0, le=8.0)
    hours_per_commit: float = Field(default=0.35, ge=0.0, le=8.0)
    hours_per_100_lines: float = Field(default=0.8, ge=0.0, le=20.0)
    hours_per_file: float = Field(default=0.15, ge=0.0, le=8.0)
    max_hours_per_task: float = Field(default=80.0, ge=1.0, le=400.0)
    agent_automatable_share_cap: float = Field(
        default=0.85,
        ge=0.0,
        le=1.0,
        description="Even a perfect pattern keeps human review overhead; caps automatable share.",
    )


class LLMSettings(BaseSettings):
    """Optional LLM enrichment. Disabled by default: the system is data-first."""

    model_config = SettingsConfigDict(env_prefix="DEVIN_PILOT_LLM_", extra="ignore")

    enabled: bool = False
    provider: str = Field(default="none", description="'none' | 'openai' | 'anthropic'")
    model: str = "gpt-4o-mini"
    api_key: SecretStr | None = None
    base_url: str | None = None
    timeout_seconds: float = Field(default=30.0, gt=0)
    max_tasks_to_classify: int = Field(default=200, ge=0, le=5000)

    @field_validator("provider")
    @classmethod
    def _known_provider(cls, value: str) -> str:
        allowed = {"none", "openai", "anthropic"}
        if value not in allowed:
            raise ValueError(f"provider must be one of {sorted(allowed)}")
        return value


class Settings(BaseSettings):
    """Root settings object, populated from the environment and ``.env``."""

    model_config = SettingsConfigDict(
        env_prefix="DEVIN_PILOT_",
        env_file=(".env",),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: str = Field(default="local")
    log_level: str = Field(default="INFO")
    data_dir: Path = Field(default=DEFAULT_DATA_DIR)
    database_url: str | None = None

    github_token: SecretStr | None = Field(default=None, validation_alias="GITHUB_TOKEN")
    github_api_url: str = "https://api.github.com"
    github_requests_per_second: float = Field(default=8.0, gt=0, le=50)
    github_max_retries: int = Field(default=5, ge=0, le=10)
    http_timeout_seconds: float = Field(default=30.0, gt=0)
    cache_ttl_seconds: int = Field(default=3600, ge=0)

    cors_allow_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")

    ingestion: IngestionSettings = Field(default_factory=IngestionSettings)
    analysis: AnalysisSettings = Field(default_factory=AnalysisSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{self.data_dir / 'devin_pilot.db'}"

    @property
    def cache_dir(self) -> Path:
        path = self.data_dir / "cache"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def has_github_token(self) -> bool:
        return self.github_token is not None and bool(self.github_token.get_secret_value())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings accessor used across the app (and FastAPI dependencies)."""
    return Settings()


def reset_settings_cache() -> None:
    """Clear the settings cache. Used by tests that patch the environment."""
    get_settings.cache_clear()
