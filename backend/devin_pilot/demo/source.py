"""Demo activity source: the synthetic generator behind the :class:`ActivitySource` seam."""

from __future__ import annotations

from collections.abc import Sequence

from devin_pilot.demo.synthetic import (
    DEMO_ORGANIZATION,
    SyntheticOrganizationSpec,
    default_repository_specs,
    generate_demo_dataset,
)
from devin_pilot.integrations.base import ProgressCallback
from devin_pilot.models.source import SourceDataset


class DemoSource:
    """Serves the synthetic dataset through the same interface as GitHub."""

    name = "demo"

    def __init__(self, spec: SyntheticOrganizationSpec | None = None) -> None:
        self._spec = spec or SyntheticOrganizationSpec(repositories=default_repository_specs())

    @property
    def organization(self) -> str:
        return self._spec.organization

    def list_repositories(self, organization: str) -> Sequence[str]:  # noqa: ARG002
        return [spec.name for spec in (self._spec.repositories or default_repository_specs())]

    def collect(
        self,
        organization: str = DEMO_ORGANIZATION,  # noqa: ARG002
        repositories: Sequence[str] | None = None,
        progress: ProgressCallback | None = None,
    ) -> SourceDataset:
        if progress is not None:
            progress("Generating synthetic engineering history", 0.1)
        dataset = generate_demo_dataset(self._spec)
        if repositories:
            wanted = set(repositories)
            dataset = dataset.model_copy(
                update={
                    "repositories": tuple(
                        repo for repo in dataset.repositories if repo.name in wanted
                    ),
                    "pull_requests": tuple(
                        pull for pull in dataset.pull_requests if pull.repository in wanted
                    ),
                    "issues": tuple(
                        issue for issue in dataset.issues if issue.repository in wanted
                    ),
                }
            )
        if progress is not None:
            progress("Synthetic dataset ready", 1.0)
        return dataset
