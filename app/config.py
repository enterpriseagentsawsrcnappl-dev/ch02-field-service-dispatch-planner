"""Runtime settings, read from environment variables (12-factor)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DISPATCH_", extra="ignore")

    database_url: str | None = None          # None: in-memory store (tests, local demo)
    model_provider: str = "offline"          # "offline" or "bedrock"
    bedrock_model_id: str = "anthropic.claude-3-5-haiku-20241022-v1:0"
    aws_region: str = "us-east-1"
    location_calculator: str | None = None   # Amazon Location route calculator name; None: haversine estimate
    replan_timeout_s: float = 60.0           # Requirement: a replan completes in under 60 seconds


@lru_cache
def get_settings() -> Settings:
    return Settings()
