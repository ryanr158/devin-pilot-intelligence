"""Typed errors raised across the application."""

from __future__ import annotations


class DevinPilotError(Exception):
    """Base class for all errors raised by this package."""


class ConfigurationError(DevinPilotError):
    """Configuration is missing or invalid (e.g. no GitHub token for a live run)."""


class SourceError(DevinPilotError):
    """A data source failed in a way we cannot recover from."""


class AuthenticationError(SourceError):
    """Credentials are missing, expired or insufficient."""


class NotFoundError(SourceError):
    """The requested organization/repository does not exist or is not visible."""


class RateLimitExceededError(SourceError):
    """The source rate limit was exhausted and waiting would exceed our budget."""

    def __init__(self, message: str, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class AnalysisError(DevinPilotError):
    """The analysis pipeline could not produce a report."""


class InsufficientDataError(AnalysisError):
    """There is not enough engineering history to make defensible recommendations."""


class ExperimentError(DevinPilotError):
    """A pilot experiment could not be executed."""


class StorageError(DevinPilotError):
    """A stored record is missing or no longer matches the current schema."""
