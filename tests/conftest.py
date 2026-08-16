"""Shared fixtures.

Tests run against the synthetic generator rather than recorded GitHub fixtures: it
produces raw activity with known characteristics, which is exactly what is needed to
assert that the analysis *derives* its conclusions.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.engine import Engine

from devin_pilot.analysis.pipeline import AnalysisPipeline
from devin_pilot.config import Settings
from devin_pilot.demo.synthetic import (
    SyntheticOrganizationSpec,
    default_repository_specs,
    generate_demo_dataset,
)
from devin_pilot.models.report import AnalysisReport
from devin_pilot.models.source import SourceDataset
from devin_pilot.service import PilotIntelligenceService
from devin_pilot.storage.database import create_db_engine
from devin_pilot.storage.store import AnalysisStore


@pytest.fixture(scope="session")
def small_spec() -> SyntheticOrganizationSpec:
    """Three repositories with different infrastructure quality; fast to analyze."""
    specs = default_repository_specs()
    wanted = {"payments-service", "internal-tools", "legacy-monolith"}
    chosen = tuple(spec for spec in specs if spec.name in wanted) or specs[:3]
    return SyntheticOrganizationSpec(lookback_days=365, repositories=chosen)


@pytest.fixture(scope="session")
def dataset(small_spec: SyntheticOrganizationSpec) -> SourceDataset:
    return generate_demo_dataset(small_spec)


@pytest.fixture(scope="session")
def settings() -> Settings:
    """Credential-free settings so results never depend on the developer's environment."""
    return Settings(database_url="sqlite://", github_token=None)


@pytest.fixture(scope="session")
def report(dataset: SourceDataset, settings: Settings) -> AnalysisReport:
    return AnalysisPipeline(settings).run(dataset)


@pytest.fixture()
def engine(tmp_path: Path) -> Iterator[Engine]:
    created = create_db_engine(Settings(database_url=f"sqlite:///{tmp_path / 'test.db'}"))
    yield created
    created.dispose()


@pytest.fixture()
def store(engine: Engine) -> AnalysisStore:
    return AnalysisStore(engine)


@pytest.fixture()
def service(store: AnalysisStore, settings: Settings) -> PilotIntelligenceService:
    return PilotIntelligenceService(store=store, settings=settings)
