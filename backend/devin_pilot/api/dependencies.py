"""FastAPI dependencies.

The service (and therefore the database engine) is created once per process and shared,
so requests do not pay for schema creation or settings parsing.
"""

from __future__ import annotations

from functools import lru_cache

from devin_pilot.config import Settings, get_settings
from devin_pilot.service import PilotIntelligenceService


@lru_cache(maxsize=1)
def get_service() -> PilotIntelligenceService:
    return PilotIntelligenceService()


def get_app_settings() -> Settings:
    return get_settings()


def reset_service_cache() -> None:
    """Used by tests that point the service at a temporary database."""
    get_service.cache_clear()
