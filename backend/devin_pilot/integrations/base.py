"""The contract every activity source must satisfy."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol, runtime_checkable

from devin_pilot.models.source import SourceDataset

ProgressCallback = Callable[[str, float], None]
"""Called with a human-readable stage description and 0..1 completion."""


@runtime_checkable
class ActivitySource(Protocol):
    """A source of engineering activity for one organization."""

    name: str

    def list_repositories(self, organization: str) -> Sequence[str]:
        """Return candidate repository names, most relevant first."""

    def collect(
        self,
        organization: str,
        repositories: Sequence[str] | None = None,
        progress: ProgressCallback | None = None,
    ) -> SourceDataset:
        """Collect a normalized dataset for the organization."""
