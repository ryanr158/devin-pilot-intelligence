"""Application service: the one place that wires sources, analysis, storage and experiments.

The API, the CLI and the tests all drive the product through this class, so there is a
single definition of what "analyze an organization" means and no duplicated
orchestration logic behind the HTTP layer.
"""

from __future__ import annotations

from collections.abc import Sequence

from devin_pilot.analysis.pipeline import AnalysisPipeline
from devin_pilot.config import Settings, get_settings
from devin_pilot.demo.source import DemoSource
from devin_pilot.errors import ConfigurationError, StorageError
from devin_pilot.experiments.executor import AgentExecutor
from devin_pilot.experiments.runner import ExperimentRunner
from devin_pilot.integrations.base import ActivitySource, ProgressCallback
from devin_pilot.integrations.github.collector import GitHubCollector
from devin_pilot.logging_config import get_logger
from devin_pilot.models.opportunity import ExperimentRun, Opportunity
from devin_pilot.models.report import AnalysisReport, AnalysisSummaryRow
from devin_pilot.models.source import SourceDataset
from devin_pilot.storage.store import AnalysisStore

logger = get_logger(__name__)


class PilotIntelligenceService:
    """Coordinates ingestion, analysis, persistence and pilot experiments."""

    def __init__(
        self,
        store: AnalysisStore | None = None,
        settings: Settings | None = None,
        pipeline: AnalysisPipeline | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._store = store or AnalysisStore()
        self._pipeline = pipeline or AnalysisPipeline(self._settings)

    @property
    def store(self) -> AnalysisStore:
        return self._store

    @property
    def settings(self) -> Settings:
        return self._settings

    # -------------------------------------------------------------------- sources
    def source(self, kind: str) -> ActivitySource:
        if kind == "demo":
            return DemoSource()
        if kind == "github":
            if not self._settings.has_github_token:
                raise ConfigurationError(
                    "A live GitHub analysis needs GITHUB_TOKEN in the environment. "
                    "Use demo mode to explore the product without credentials."
                )
            return GitHubCollector(settings=self._settings)
        raise ConfigurationError(f"Unknown source '{kind}'. Use 'demo' or 'github'.")

    def list_repositories(self, kind: str, organization: str) -> tuple[str, ...]:
        return tuple(self.source(kind).list_repositories(organization))

    # ------------------------------------------------------------------- analysis
    def analyze(
        self,
        organization: str,
        kind: str = "demo",
        repositories: Sequence[str] | None = None,
        progress: ProgressCallback | None = None,
        persist: bool = True,
    ) -> AnalysisReport:
        source = self.source(kind)
        dataset = source.collect(organization, repositories, progress)
        return self.analyze_dataset(dataset, progress=progress, persist=persist)

    def analyze_dataset(
        self,
        dataset: SourceDataset,
        progress: ProgressCallback | None = None,
        persist: bool = True,
    ) -> AnalysisReport:
        if progress is not None:
            progress("Mining engineering tasks and scoring patterns", 0.75)
        report = self._pipeline.run(dataset)
        if persist:
            self._store.save_analysis(report, dataset)
        if progress is not None:
            progress("Analysis complete", 1.0)
        return report

    def list_analyses(self, limit: int = 50) -> tuple[AnalysisSummaryRow, ...]:
        return self._store.list_analyses(limit)

    def get_analysis(self, analysis_id: str) -> AnalysisReport:
        return self._store.get_analysis(analysis_id)

    def latest_analysis(self) -> AnalysisReport | None:
        return self._store.latest_analysis()

    def delete_analysis(self, analysis_id: str) -> None:
        self._store.delete_analysis(analysis_id)

    def opportunity(self, analysis_id: str, opportunity_id: str) -> Opportunity:
        report = self.get_analysis(analysis_id)
        found = report.opportunity(opportunity_id)
        if found is None:
            raise StorageError(
                f"Opportunity '{opportunity_id}' is not part of analysis '{analysis_id}'."
            )
        return found

    # ---------------------------------------------------------------- experiments
    def run_experiment(
        self,
        analysis_id: str,
        opportunity_id: str,
        executor: AgentExecutor | None = None,
        persist: bool = True,
    ) -> ExperimentRun:
        report = self.get_analysis(analysis_id)
        opportunity = report.opportunity(opportunity_id)
        if opportunity is None:
            raise StorageError(
                f"Opportunity '{opportunity_id}' is not part of analysis '{analysis_id}'."
            )
        dataset = self._store.get_dataset(analysis_id)
        run = ExperimentRunner(executor).run(analysis_id, opportunity, dataset.repositories)
        if persist:
            self._store.save_experiment(run)
        return run

    def list_experiments(
        self, analysis_id: str | None = None, opportunity_id: str | None = None
    ) -> tuple[ExperimentRun, ...]:
        return self._store.list_experiments(analysis_id, opportunity_id)

    def get_experiment(self, experiment_id: str) -> ExperimentRun:
        return self._store.get_experiment(experiment_id)

    # ----------------------------------------------------------------- convenience
    def ensure_demo_analysis(self) -> AnalysisReport:
        """Return the newest demo analysis, generating one if the database is empty.

        This is what makes the dashboard useful on first load without a setup step.
        """
        existing = self._store.latest_analysis()
        if existing is not None:
            return existing
        logger.info("no stored analysis found; generating the demo analysis")
        return self.analyze(DemoSource().organization, "demo")
