"""Aggregate metrics for a group of engineering tasks."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime

from devin_pilot.models.task import TaskObservation, TaskPatternMetrics


def median(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return float((ordered[mid - 1] + ordered[mid]) / 2)


def optional_median(values: Sequence[float | None]) -> float | None:
    present = [value for value in values if value is not None]
    if not present:
        return None
    return round(median(present), 3)


def percentile(values: Sequence[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return float(ordered[index])


def share(count: int, total: int) -> float:
    return round(count / total, 4) if total else 0.0


def rate(predicate_values: Sequence[bool]) -> float:
    if not predicate_values:
        return 0.0
    return round(sum(1 for value in predicate_values if value) / len(predicate_values), 4)


def optional_rate(values: Sequence[bool | None]) -> float | None:
    present = [value for value in values if value is not None]
    if not present:
        return None
    return round(sum(1 for value in present if value) / len(present), 4)


def coefficient_of_variation(values: Sequence[float]) -> float:
    """Dispersion normalized by the mean; a proxy for predictability of task size."""
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    if mean <= 0:
        return 0.0
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    return round(math.sqrt(variance) / mean, 4)


def directory_sets(tasks: Sequence[TaskObservation]) -> list[frozenset[str]]:
    """Directory tokens per task, taken from the similarity text.

    ``TaskObservation.text`` already encodes changed directories as ``dir_*`` tokens,
    which keeps this dependency-free and avoids re-reading the raw dataset.
    """
    sets: list[frozenset[str]] = []
    for task in tasks:
        sets.append(
            frozenset(token for token in task.text.split() if token.startswith("dir_"))
        )
    return sets


def mean_jaccard(sets: Sequence[frozenset[str]], sample_limit: int = 60) -> float:
    """Mean pairwise Jaccard overlap, sampled for large groups."""
    usable = [item for item in sets if item]
    if len(usable) < 2:
        return 0.0
    if len(usable) > sample_limit:
        step = len(usable) / sample_limit
        usable = [usable[int(index * step)] for index in range(sample_limit)]
    total = 0.0
    pairs = 0
    for i in range(len(usable)):
        for j in range(i + 1, len(usable)):
            union = usable[i] | usable[j]
            if not union:
                continue
            total += len(usable[i] & usable[j]) / len(union)
            pairs += 1
    return round(total / pairs, 4) if pairs else 0.0


def observation_window_days(tasks: Sequence[TaskObservation]) -> float:
    if not tasks:
        return 0.0
    stamps = [task.created_at for task in tasks]
    return round((max(stamps) - min(stamps)).total_seconds() / 86400.0, 2)


def compute_pattern_metrics(
    tasks: Sequence[TaskObservation],
    *,
    window_start: datetime,
    window_end: datetime,
    title_similarity: float = 0.0,
) -> TaskPatternMetrics:
    """Aggregate one cluster of tasks into evidence-derived metrics.

    Annual frequency uses the *analysis window*, not the span of the cluster's own
    tasks: a pattern with three tasks clustered in one week should not be reported as
    happening 150 times a year.
    """
    if not tasks:
        return TaskPatternMetrics()

    window_days = max(1.0, (window_end - window_start).total_seconds() / 86400.0)
    features = [task.features for task in tasks]
    hours_values = [feature.estimated_engineering_hours for feature in features]
    churn_values = [float(feature.churn) for feature in features]

    tasks_per_year = round(len(tasks) * 365.0 / window_days, 2)
    median_hours = round(median(hours_values), 3)
    total_hours = round(sum(hours_values), 2)
    annual_hours = round(total_hours * 365.0 / window_days, 1)

    return TaskPatternMetrics(
        task_count=len(tasks),
        tasks_per_year=tasks_per_year,
        observation_window_days=round(window_days, 2),
        repositories=tuple(sorted({task.repository for task in tasks})),
        distinct_authors=len({task.author for task in tasks}),
        median_files_changed=round(median([float(f.files_changed) for f in features]), 2),
        median_churn=round(median(churn_values), 2),
        median_commits=round(median([float(f.commit_count) for f in features]), 2),
        p90_files_changed=round(percentile([float(f.files_changed) for f in features], 0.9), 2),
        median_hours_to_merge=optional_median([f.hours_pr_to_merge for f in features]),
        median_hours_to_first_review=optional_median(
            [f.hours_pr_to_first_review for f in features]
        ),
        median_review_cycles=round(median([float(f.review_cycles) for f in features]), 2),
        merge_rate=rate([f.merged for f in features]),
        revert_rate=rate([f.reverted for f in features]),
        ci_coverage=rate([f.ci_present for f in features]),
        ci_pass_rate=rate([f.ci_passed for f in features if f.ci_present]),
        ci_first_attempt_pass_rate=optional_rate(
            [f.ci_first_attempt_passed for f in features]
        ),
        changes_requested_rate=rate([f.changes_requested_count > 0 for f in features]),
        test_touch_rate=rate([f.touches_tests for f in features]),
        linked_issue_rate=rate([f.has_linked_issue for f in features]),
        title_similarity=round(min(1.0, max(0.0, title_similarity)), 4),
        file_overlap=mean_jaccard(directory_sets(tasks)),
        size_dispersion=coefficient_of_variation(churn_values),
        estimated_annual_hours=annual_hours,
        median_task_hours=median_hours,
    )
