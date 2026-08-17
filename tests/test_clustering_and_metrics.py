"""Pattern discovery and the metrics that describe a pattern."""

from __future__ import annotations

from datetime import timedelta

from devin_pilot.analysis.clustering import AgglomerativePatternDiscoverer
from devin_pilot.analysis.features import FeatureExtractor
from devin_pilot.analysis.metrics import (
    coefficient_of_variation,
    compute_pattern_metrics,
    mean_jaccard,
    median,
    optional_median,
    rate,
)
from devin_pilot.config import AnalysisSettings
from devin_pilot.models.source import CIStatus, PullRequest
from devin_pilot.models.task import TaskCategory, TaskObservation
from factories import NOW, make_pull_request

WINDOW_START = NOW - timedelta(days=365)
WINDOW_END = NOW


def tasks_from(pulls: tuple[PullRequest, ...]) -> tuple[TaskObservation, ...]:
    return FeatureExtractor(AnalysisSettings()).extract_many(pulls)


_PACKAGES = (
    "lodash",
    "express",
    "requests",
    "pytest",
    "urllib3",
    "jinja",
    "redis",
    "axios",
)


def dependency_pulls(count: int, start: int = 1) -> tuple[PullRequest, ...]:
    """Recurring dependency bumps: similar shape, different package each time."""
    return tuple(
        make_pull_request(
            start + index,
            title=(
                f"chore(deps): bump {_PACKAGES[index % len(_PACKAGES)]} "
                "to the latest patch release"
            ),
            files=("services/api/package.json", "services/api/package-lock.json"),
        )
        for index in range(count)
    )


def test_median_and_rate_helpers_handle_empty_input() -> None:
    assert median(()) == 0.0
    assert median((3.0, 1.0, 2.0)) == 2.0
    assert optional_median((None, None)) is None
    assert optional_median((None, 4.0, 6.0)) == 5.0
    assert rate(()) == 0.0
    assert rate((True, False, True, True)) == 0.75


def test_dispersion_and_overlap_are_bounded() -> None:
    assert coefficient_of_variation((5.0, 5.0, 5.0)) == 0.0
    assert coefficient_of_variation((1.0, 100.0)) > 0.5
    assert mean_jaccard(()) == 0.0
    assert mean_jaccard((frozenset({"src"}), frozenset({"src"}))) == 1.0
    assert mean_jaccard((frozenset({"src"}), frozenset({"docs"}))) == 0.0


def test_annual_frequency_uses_the_analysis_window_not_the_cluster_span() -> None:
    burst = tuple(
        make_pull_request(index, created_at=NOW - timedelta(days=index)) for index in range(1, 6)
    )
    metrics = compute_pattern_metrics(
        tasks_from(burst), window_start=WINDOW_START, window_end=WINDOW_END
    )

    assert metrics.task_count == 5
    # Five tasks in one week across a 365-day window is ~5/year, not ~260/year.
    assert 4.5 <= metrics.tasks_per_year <= 5.5
    assert metrics.observation_window_days == 365.0
    assert metrics.estimated_annual_hours > 0


def test_metrics_summarize_verification_and_outcome_rates() -> None:
    pulls = dependency_pulls(4) + (make_pull_request(50, merged=False, ci=CIStatus.FAILURE),)
    metrics = compute_pattern_metrics(
        tasks_from(pulls), window_start=WINDOW_START, window_end=WINDOW_END
    )

    assert metrics.merge_rate == 0.8
    assert metrics.ci_coverage == 1.0
    assert metrics.ci_pass_rate == 0.8
    assert metrics.revert_rate == 0.0
    assert metrics.repositories == ("repo-a",)


def test_repetitive_work_forms_a_pattern_with_high_similarity() -> None:
    discoverer = AgglomerativePatternDiscoverer(AnalysisSettings())
    result = discoverer.discover(tasks_from(dependency_pulls(20)), WINDOW_START, WINDOW_END)

    assert result.patterns
    pattern = result.patterns[0]
    assert pattern.dominant_category is TaskCategory.DEPENDENCY_UPGRADE
    assert pattern.metrics.title_similarity > 0.2
    assert pattern.metrics.file_overlap == 1.0
    assert pattern.category_purity == 1.0
    assert pattern.keywords


def test_categories_below_the_minimum_do_not_become_patterns() -> None:
    settings = AnalysisSettings(min_tasks_per_pattern=5)
    tasks = tasks_from(dependency_pulls(3))
    result = AgglomerativePatternDiscoverer(settings).discover(tasks, WINDOW_START, WINDOW_END)

    assert result.patterns == ()
    assert set(result.unpatterned_task_keys) == {task.key for task in tasks}


def test_varied_work_is_pooled_into_mixed_work_rather_than_dropped() -> None:
    """Every observed task must be accounted for: patterned or explicitly unpatterned."""
    varied = tuple(
        make_pull_request(
            index,
            title=f"Fix {word} handling in the {word} service",
            body=f"Bug report about {word}.",
            files=(f"src/{word}.ts",),
            labels=("bug",),
        )
        for index, word in enumerate(
            ("refund", "payout", "invoice", "ledger", "webhook", "cursor", "retry", "timeout"),
            start=1,
        )
    )
    tasks = tasks_from(varied)
    result = AgglomerativePatternDiscoverer(AnalysisSettings()).discover(
        tasks, WINDOW_START, WINDOW_END
    )

    accounted = {key for pattern in result.patterns for key in pattern.task_keys}
    accounted.update(result.unpatterned_task_keys)
    assert accounted == {task.key for task in tasks}


def test_discovery_is_deterministic() -> None:
    tasks = tasks_from(dependency_pulls(24))
    discoverer = AgglomerativePatternDiscoverer(AnalysisSettings())
    first = discoverer.discover(tasks, WINDOW_START, WINDOW_END)
    second = discoverer.discover(tasks, WINDOW_START, WINDOW_END)

    assert [p.id for p in first.patterns] == [p.id for p in second.patterns]
    assert [p.metrics for p in first.patterns] == [p.metrics for p in second.patterns]
