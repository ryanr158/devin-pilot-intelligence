"""Service orchestration: ingestion, analysis, persistence and experiments."""

from __future__ import annotations

import pytest

from devin_pilot.config import Settings
from devin_pilot.demo.source import DemoSource
from devin_pilot.errors import ConfigurationError, ExperimentError, StorageError
from devin_pilot.models.report import AnalysisReport
from devin_pilot.models.source import SourceDataset
from devin_pilot.service import PilotIntelligenceService
from devin_pilot.storage.store import AnalysisStore


def test_analyze_dataset_persists_and_reloads(
    service: PilotIntelligenceService, dataset: SourceDataset
) -> None:
    report = service.analyze_dataset(dataset)

    assert service.get_analysis(report.id) == report
    assert service.latest_analysis() == report
    assert [row.id for row in service.list_analyses()] == [report.id]


def test_analyze_dataset_can_skip_persistence(
    service: PilotIntelligenceService, dataset: SourceDataset
) -> None:
    service.analyze_dataset(dataset, persist=False)
    assert service.latest_analysis() is None


def test_progress_callback_receives_monotonic_updates(
    service: PilotIntelligenceService, dataset: SourceDataset
) -> None:
    seen: list[tuple[str, float]] = []
    service.analyze_dataset(dataset, progress=lambda message, fraction: seen.append(
        (message, fraction)
    ))

    assert seen
    assert [fraction for _, fraction in seen] == sorted(fraction for _, fraction in seen)
    assert seen[-1][1] == 1.0


def test_demo_source_needs_no_credentials(service: PilotIntelligenceService) -> None:
    assert isinstance(service.source("demo"), DemoSource)
    assert service.list_repositories("demo", DemoSource().organization)


def test_github_source_requires_a_token(store: AnalysisStore) -> None:
    service = PilotIntelligenceService(
        store=store, settings=Settings(database_url="sqlite://", github_token=None)
    )
    with pytest.raises(ConfigurationError, match="GITHUB_TOKEN"):
        service.source("github")


def test_unknown_source_is_rejected(service: PilotIntelligenceService) -> None:
    with pytest.raises(ConfigurationError, match="Unknown source"):
        service.source("gitlab")


def test_cold_start_seeds_the_demo_analysis_then_reuses_it(
    service: PilotIntelligenceService, dataset: SourceDataset
) -> None:
    existing = service.analyze_dataset(dataset)
    assert service.ensure_demo_analysis() == existing


def test_experiments_are_persisted_against_the_analysis(
    service: PilotIntelligenceService, dataset: SourceDataset
) -> None:
    report = service.analyze_dataset(dataset)
    opportunity = next(o for o in report.opportunities if o.pilot is not None)

    run = service.run_experiment(report.id, opportunity.id)

    assert run.is_simulated is True
    assert service.store.get_experiment(run.id) == run
    assert service.list_experiments(report.id) == (run,)


def test_experiment_on_unknown_opportunity_fails_clearly(
    service: PilotIntelligenceService, dataset: SourceDataset
) -> None:
    report = service.analyze_dataset(dataset)
    with pytest.raises(StorageError, match="not part of analysis"):
        service.run_experiment(report.id, "opp-nonexistent")


def test_experiment_on_human_led_work_fails_clearly(
    service: PilotIntelligenceService, dataset: SourceDataset
) -> None:
    report: AnalysisReport = service.analyze_dataset(dataset)
    human_led = report.human_led[0]
    with pytest.raises(ExperimentError):
        service.run_experiment(report.id, human_led.id)
