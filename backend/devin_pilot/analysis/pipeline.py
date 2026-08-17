"""The analysis pipeline.

Raw activity in, ranked and explained deployment recommendations out:

    SourceDataset -> TaskObservation[] -> TaskPattern[] -> SuitabilityScore
                  -> Opportunity[] (ranked, evidenced) -> PilotPlan -> AnalysisReport

The pipeline is deterministic: the same dataset always produces the same report, which
is what makes the recommendations arguable rather than magical.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from devin_pilot.analysis.clustering import AgglomerativePatternDiscoverer, PatternDiscoverer
from devin_pilot.analysis.evidence import build_evidence
from devin_pilot.analysis.features import FeatureExtractor
from devin_pilot.analysis.metrics import optional_median, rate
from devin_pilot.analysis.pilot import build_pilot_plan
from devin_pilot.analysis.ranking import (
    automatable_annual_hours,
    impact_level,
    priority_components,
    priority_score,
)
from devin_pilot.analysis.suitability import PatternContext, SuitabilityScorer, is_human_led
from devin_pilot.config import Settings, get_settings
from devin_pilot.errors import InsufficientDataError
from devin_pilot.logging_config import get_logger
from devin_pilot.models.opportunity import (
    Confidence,
    Opportunity,
    ScoreComponent,
    SuitabilityScore,
    Verdict,
)
from devin_pilot.models.report import AnalysisReport, OrganizationSummary, RepositorySummary
from devin_pilot.models.source import Repository, SourceDataset
from devin_pilot.models.task import TaskObservation, TaskPattern

logger = get_logger(__name__)


_READINESS_GAP_LABELS: tuple[tuple[str, str], ...] = (
    ("has_ci", "no CI"),
    ("has_tests", "no test suite"),
    ("has_lint_config", "no lint config"),
    ("has_type_checking", "no type checking"),
    ("has_setup_docs", "no setup docs"),
    ("has_dependency_manifest", "no dependency manifest"),
    ("has_containerization", "no container definition"),
)


def _readiness_gaps(repository: Repository) -> tuple[str, ...]:
    infra = repository.infrastructure
    return tuple(
        label
        for attribute, label in _READINESS_GAP_LABELS
        if not bool(infra.model_dump()[attribute])
    )


@dataclass(frozen=True)
class _ScoredPattern:
    """A pattern with everything derived from it, computed once."""

    pattern: TaskPattern
    context: PatternContext
    suitability: SuitabilityScore
    automatable: float
    components: tuple[ScoreComponent, ...]
    verdict: Verdict


class AnalysisPipeline:
    """Runs mining, discovery, scoring, ranking and pilot planning over a dataset."""

    def __init__(
        self,
        settings: Settings | None = None,
        discoverer: PatternDiscoverer | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        analysis = self._settings.analysis
        self._extractor = FeatureExtractor(analysis)
        self._discoverer = discoverer or AgglomerativePatternDiscoverer(analysis)
        self._scorer = SuitabilityScorer(analysis)

    # ------------------------------------------------------------------ public
    def run(self, dataset: SourceDataset) -> AnalysisReport:
        if not dataset.pull_requests:
            raise InsufficientDataError(
                "No pull requests were collected, so there is no engineering work to analyze."
            )

        tasks = self._extractor.extract_many(dataset.pull_requests, dataset.issues)
        if not tasks:
            raise InsufficientDataError(
                "All collected pull requests are still open; no completed tasks to mine."
            )

        window_end = dataset.collected_at
        window_start = min(
            (task.created_at for task in tasks),
            default=window_end - timedelta(days=self._settings.ingestion.lookback_days),
        )
        logger.info(
            "mining %d tasks from %d pull requests across %d repositories",
            len(tasks),
            len(dataset.pull_requests),
            len(dataset.repositories),
        )

        discovery = self._discoverer.discover(tasks, window_start, window_end)
        if not discovery.patterns:
            raise InsufficientDataError(
                "No recurring task pattern reached the minimum evidence threshold "
                f"({self._settings.analysis.min_tasks_per_pattern} tasks)."
            )

        task_index = {task.key: task for task in tasks}
        repo_index = {repo.name: repo for repo in dataset.repositories}

        scored = [
            self._score_pattern(pattern, task_index, repo_index)
            for pattern in discovery.patterns
        ]
        # Every opportunity we recommend piloting carries an executable plan: a
        # "pilot now" verdict with nothing to run would not be actionable, and the
        # experiment loop needs concrete tasks. Work we do not recommend gets no plan.
        pilot_candidates = {
            item.pattern.id for item in scored if item.verdict is Verdict.PILOT_NOW
        }

        opportunities: list[Opportunity] = []
        human_led: list[Opportunity] = []
        for item in scored:
            pattern, context, suitability = item.pattern, item.context, item.suitability
            automatable, components, verdict = item.automatable, item.components, item.verdict
            plan = (
                build_pilot_plan(pattern, suitability, context, self._settings.analysis)
                if pattern.id in pilot_candidates
                else None
            )

            opportunity = Opportunity(
                id=f"opp-{pattern.id}",
                pattern_id=pattern.id,
                name=pattern.name,
                summary=pattern.summary,
                category=pattern.dominant_category,
                verdict=verdict,
                suitability=suitability,
                priority_score=priority_score(components),
                priority_components=components,
                impact=impact_level(automatable, pattern.metrics.tasks_per_year),
                tasks_per_year=pattern.metrics.tasks_per_year,
                estimated_annual_hours=pattern.metrics.estimated_annual_hours,
                automatable_annual_hours=automatable,
                repositories=pattern.metrics.repositories,
                evidence_count=pattern.metrics.task_count,
                evidence=build_evidence(context.tasks, pattern.metrics),
                pilot=plan,
            )
            if verdict is Verdict.HUMAN_LED:
                human_led.append(opportunity)
            else:
                opportunities.append(opportunity)

        opportunities = self._ranked(opportunities)
        human_led = self._ranked(human_led)

        report_id = self._report_id(dataset)
        summary = self._summary(dataset, tasks, discovery.patterns, opportunities, human_led)
        return AnalysisReport(
            id=report_id,
            created_at=datetime.now(tz=timezone.utc),
            organization=dataset.organization,
            summary=summary,
            patterns=discovery.patterns,
            tasks=tasks,
            opportunities=tuple(opportunities),
            human_led=tuple(human_led),
        )

    # ------------------------------------------------------------------ internals
    def _context(
        self,
        pattern: TaskPattern,
        task_index: dict[str, TaskObservation],
        repo_index: dict[str, Repository],
    ) -> PatternContext:
        pattern_tasks = tuple(
            task_index[key] for key in pattern.task_keys if key in task_index
        )
        repositories = tuple(
            repo_index[name] for name in pattern.metrics.repositories if name in repo_index
        )
        return PatternContext(tasks=pattern_tasks, repositories=repositories)

    def _score_pattern(
        self,
        pattern: TaskPattern,
        task_index: dict[str, TaskObservation],
        repo_index: dict[str, Repository],
    ) -> _ScoredPattern:
        context = self._context(pattern, task_index, repo_index)
        suitability = self._scorer.score(pattern, context)
        automatable = automatable_annual_hours(
            pattern, suitability, self._settings.analysis.agent_automatable_share_cap
        )
        return _ScoredPattern(
            pattern=pattern,
            context=context,
            suitability=suitability,
            automatable=automatable,
            components=priority_components(pattern, suitability, context, automatable),
            verdict=self._verdict(pattern, suitability, context),
        )

    def _verdict(
        self,
        pattern: TaskPattern,
        suitability: SuitabilityScore,
        context: PatternContext,
    ) -> Verdict:
        analysis = self._settings.analysis
        if is_human_led(pattern, suitability, analysis):
            return Verdict.HUMAN_LED
        if suitability.blockers:
            # The work looks automatable but the repository cannot verify it yet.
            return Verdict.NEEDS_INVESTMENT
        if (
            suitability.score >= analysis.min_suitability_for_pilot
            and suitability.confidence is not Confidence.LOW
            and context.best_readiness >= 0.6
        ):
            return Verdict.PILOT_NOW
        return Verdict.PILOT_LATER

    @staticmethod
    def _ranked(opportunities: list[Opportunity]) -> list[Opportunity]:
        ordered = sorted(opportunities, key=lambda item: (-item.priority_score, item.id))
        return [
            opportunity.model_copy(update={"rank": index})
            for index, opportunity in enumerate(ordered, start=1)
        ]

    @staticmethod
    def _report_id(dataset: SourceDataset) -> str:
        digest = hashlib.sha256(
            "|".join(
                [
                    dataset.organization,
                    dataset.source.value,
                    dataset.collected_at.isoformat(),
                    str(len(dataset.pull_requests)),
                ]
            ).encode("utf-8")
        ).hexdigest()[:12]
        return f"analysis-{digest}"

    def _summary(
        self,
        dataset: SourceDataset,
        tasks: Sequence[TaskObservation],
        patterns: Sequence[TaskPattern],
        opportunities: Sequence[Opportunity],
        human_led: Sequence[Opportunity],
    ) -> OrganizationSummary:
        window_end = dataset.collected_at
        window_start = min((task.created_at for task in tasks), default=window_end)
        window_days = max(1.0, (window_end - window_start).total_seconds() / 86400.0)

        all_opportunities = [*opportunities, *human_led]
        suitabilities = [item.suitability.score for item in all_opportunities]
        caveats = list(dataset.notes)
        if dataset.truncated:
            caveats.append(
                "Collection was truncated by ingestion limits or rate limiting; totals are "
                "lower bounds."
            )
        unmatched = len(tasks) - sum(len(pattern.task_keys) for pattern in patterns)
        if unmatched > 0:
            caveats.append(
                f"{unmatched} mined tasks did not join a pattern with enough evidence and are "
                "excluded from opportunity totals."
            )

        return OrganizationSummary(
            organization=dataset.organization,
            source=dataset.source,
            repositories_analyzed=len(dataset.repositories),
            pull_requests_analyzed=len(dataset.pull_requests),
            issues_analyzed=len(dataset.issues),
            contributors=len(dataset.contributors),
            tasks_mined=len(tasks),
            patterns_discovered=len(patterns),
            high_confidence_opportunities=sum(
                1
                for item in opportunities
                if item.suitability.confidence is Confidence.HIGH
                and item.verdict is Verdict.PILOT_NOW
            ),
            estimated_annual_hours=round(
                sum(item.estimated_annual_hours for item in all_opportunities), 1
            ),
            automatable_annual_hours=round(
                sum(item.automatable_annual_hours for item in opportunities), 1
            ),
            average_suitability=round(
                sum(suitabilities) / len(suitabilities), 1
            )
            if suitabilities
            else 0.0,
            window_start=window_start,
            window_end=window_end,
            observation_window_days=round(window_days, 1),
            category_distribution=tuple(
                Counter(task.category for task in tasks).most_common()
            ),
            repositories=self._repository_summaries(dataset, tasks),
            data_caveats=tuple(dict.fromkeys(caveats)),
        )

    @staticmethod
    def _repository_summaries(
        dataset: SourceDataset, tasks: Sequence[TaskObservation]
    ) -> tuple[RepositorySummary, ...]:
        tasks_by_repo: dict[str, list[TaskObservation]] = {}
        for task in tasks:
            tasks_by_repo.setdefault(task.repository, []).append(task)
        issues_by_repo = Counter(issue.repository for issue in dataset.issues)

        summaries: list[RepositorySummary] = []
        for repository in dataset.repositories:
            repo_tasks = tasks_by_repo.get(repository.name, [])
            with_ci = [task for task in repo_tasks if task.features.ci_present]
            contributors = {task.author for task in repo_tasks}
            summaries.append(
                RepositorySummary(
                    name=repository.name,
                    primary_language=repository.primary_language,
                    pull_requests=len(repo_tasks),
                    issues=issues_by_repo.get(repository.name, 0),
                    contributors=len(contributors),
                    merge_rate=rate([task.features.merged for task in repo_tasks]),
                    ci_pass_rate=rate([task.features.ci_passed for task in with_ci]),
                    median_hours_to_merge=optional_median(
                        [task.features.hours_pr_to_merge for task in repo_tasks]
                    ),
                    agent_readiness=repository.infrastructure.readiness,
                    readiness_gaps=_readiness_gaps(repository),
                    top_categories=tuple(
                        (category.value, count)
                        for category, count in Counter(
                            task.category for task in repo_tasks
                        ).most_common(4)
                    ),
                    estimated_annual_hours=round(
                        sum(task.features.estimated_engineering_hours for task in repo_tasks),
                        1,
                    ),
                )
            )
        summaries.sort(key=lambda item: -item.estimated_annual_hours)
        return tuple(summaries)
