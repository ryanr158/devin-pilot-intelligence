"""Suitability scoring: interpretable, evidence-driven, and reconstructable."""

from __future__ import annotations

from devin_pilot.analysis.clustering import AgglomerativePatternDiscoverer
from devin_pilot.analysis.features import FeatureExtractor
from devin_pilot.analysis.suitability import PatternContext, SuitabilityScorer, is_human_led
from devin_pilot.config import AnalysisSettings
from devin_pilot.models.opportunity import SuitabilityScore
from devin_pilot.models.source import CIStatus, PullRequest
from devin_pilot.models.task import TaskCategory, TaskPattern
from factories import make_pull_request, make_repository
from test_clustering_and_metrics import WINDOW_END, WINDOW_START, dependency_pulls

SETTINGS = AnalysisSettings()


def pattern_of(pulls: tuple[PullRequest, ...]) -> TaskPattern:
    tasks = FeatureExtractor(SETTINGS).extract_many(pulls)
    result = AgglomerativePatternDiscoverer(SETTINGS).discover(tasks, WINDOW_START, WINDOW_END)
    assert result.patterns, "fixture should produce at least one pattern"
    return max(result.patterns, key=lambda pattern: pattern.metrics.task_count)


def score_of(pulls: tuple[PullRequest, ...], **repo_kwargs: bool) -> SuitabilityScore:
    pattern = pattern_of(pulls)
    tasks = FeatureExtractor(SETTINGS).extract_many(pulls)
    context = PatternContext(tasks=tasks, repositories=(make_repository(**repo_kwargs),))
    return SuitabilityScorer(SETTINGS).score(pattern, context)


def architecture_pulls(count: int) -> tuple[PullRequest, ...]:
    """Big, ambiguous, heavily reviewed work with architectural judgement in it."""
    return tuple(
        make_pull_request(
            index,
            title=f"Redesign the {name} boundary between services",
            body="Architecture change. Needs a decision about ownership and migration order.",
            files=tuple(f"src/{name}/module_{position}.ts" for position in range(14)),
            additions=1400,
            deletions=900,
            commits=18,
            reviewers=("a.rivera", "s.okafor", "m.chen"),
            review_cycles=4,
            changes_requested=True,
            labels=("architecture",),
            author="s.okafor",
            hours_to_merge=340.0,
        )
        for index, name in enumerate(
            ("events", "billing", "identity", "search", "ledger", "gateway"), start=1
        )
    )[:count]


def test_score_is_the_sum_of_its_components() -> None:
    score = score_of(dependency_pulls(24))

    positives = sum(c.contribution for c in score.components if c.direction > 0)
    penalties = -sum(c.contribution for c in score.components if c.direction < 0)
    assert score.positives_total == round(positives, 2)
    assert score.penalties_total == round(penalties, 2)
    assert score.score == round(max(0.0, min(100.0, positives - penalties)), 1)
    for component in score.components:
        assert component.contribution == round(
            component.direction * component.weight * component.value, 2
        )
        assert component.evidence, f"{component.key} must cite its measurements"


def test_repetitive_verifiable_work_scores_far_above_architecture_work() -> None:
    repetitive = score_of(dependency_pulls(24))
    architecture = score_of(architecture_pulls(6))

    assert repetitive.score > architecture.score + 20
    assert repetitive.strengths
    assert any("architect" in risk.lower() for risk in architecture.risks)


def test_architecture_work_is_classified_human_led() -> None:
    pulls = architecture_pulls(6)
    pattern = pattern_of(pulls)
    score = score_of(pulls)

    assert pattern.dominant_category is TaskCategory.ARCHITECTURE
    assert is_human_led(pattern, score, SETTINGS) is True


def test_missing_ci_and_tests_lower_the_score_and_raise_blockers() -> None:
    with_infra = score_of(dependency_pulls(24))
    without_infra = score_of(dependency_pulls(24), has_ci=False, has_tests=False)

    assert without_infra.score < with_infra.score
    assert without_infra.blockers
    assert with_infra.blockers == ()


def test_failing_history_reduces_the_historical_success_component() -> None:
    healthy = dependency_pulls(24)
    unhealthy = tuple(
        pull.model_copy(update={"was_reverted": True, "ci_status": CIStatus.FAILURE})
        for pull in healthy
    )

    def component(score: SuitabilityScore, key: str) -> float:
        return next(c.value for c in score.components if c.key == key)

    assert component(score_of(unhealthy), "historical_success") < component(
        score_of(healthy), "historical_success"
    )


def test_confidence_reflects_the_amount_of_evidence() -> None:
    thin = score_of(dependency_pulls(6))
    thick = score_of(dependency_pulls(40))

    assert thick.confidence.value != "low" or thin.confidence.value == "low"
    assert thin.confidence_reasons
    assert thick.confidence_reasons


def test_scoring_is_deterministic() -> None:
    assert score_of(dependency_pulls(24)) == score_of(dependency_pulls(24))
