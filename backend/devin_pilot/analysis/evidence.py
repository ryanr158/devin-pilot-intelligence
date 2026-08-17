"""Evidence selection.

Every recommendation has to be traceable back to specific pull requests, otherwise a
Deployed Engineer cannot argue with it in front of a customer. This module picks the
historical tasks that best characterize a pattern (closest to its medians) and renders
them as :class:`EvidenceItem` rows for the evidence explorer.
"""

from __future__ import annotations

from collections.abc import Sequence

from devin_pilot.models.opportunity import EvidenceItem
from devin_pilot.models.source import CIStatus
from devin_pilot.models.task import TaskObservation, TaskPatternMetrics


def _typicality(task: TaskObservation, metrics: TaskPatternMetrics) -> float:
    """Distance from the pattern's medians; lower is more representative."""
    features = task.features

    def relative(value: float, median: float) -> float:
        if median <= 0:
            return 0.0 if value <= 0 else 1.0
        return abs(value - median) / median

    distance = (
        1.0 * relative(features.files_changed, metrics.median_files_changed)
        + 0.8 * relative(features.churn, metrics.median_churn)
        + 0.5 * relative(features.commit_count, metrics.median_commits)
        + 0.4 * relative(features.review_cycles, metrics.median_review_cycles)
    )
    # A representative example should also be a *successful* one: an agent pilot
    # modelled on a reverted or abandoned task teaches nothing.
    if not features.merged:
        distance += 2.0
    if features.reverted:
        distance += 3.0
    if not features.ci_present:
        distance += 0.5
    return distance


def rank_by_typicality(
    tasks: Sequence[TaskObservation], metrics: TaskPatternMetrics
) -> tuple[TaskObservation, ...]:
    """Pattern tasks ordered from most to least representative (stable)."""
    return tuple(
        sorted(tasks, key=lambda task: (_typicality(task, metrics), task.key))
    )


def _ci_label(task: TaskObservation) -> str:
    features = task.features
    if not features.ci_present:
        return CIStatus.NONE.value
    return CIStatus.SUCCESS.value if features.ci_passed else CIStatus.FAILURE.value


def to_evidence_item(task: TaskObservation, *, representative: bool = False) -> EvidenceItem:
    features = task.features
    return EvidenceItem(
        task_key=task.key,
        repository=task.repository,
        number=task.number,
        title=task.title,
        url=task.url,
        files_changed=features.files_changed,
        churn=features.churn,
        commits=features.commit_count,
        reviewers=features.reviewer_count,
        review_cycles=features.review_cycles,
        ci=_ci_label(task),
        merged=features.merged,
        hours_to_merge=(
            round(features.hours_pr_to_merge, 1)
            if features.hours_pr_to_merge is not None
            else None
        ),
        estimated_hours=round(features.estimated_engineering_hours, 2),
        created_at=task.created_at,
        representative=representative,
    )


def build_evidence(
    tasks: Sequence[TaskObservation],
    metrics: TaskPatternMetrics,
    *,
    limit: int = 12,
    representative_count: int = 3,
) -> tuple[EvidenceItem, ...]:
    """Evidence rows for a pattern: the most typical tasks, then recent ones.

    Mixing typical and recent examples matters: typical examples justify the score,
    recent examples prove the work is still happening.
    """
    ordered = rank_by_typicality(tasks, metrics)
    representative = ordered[:representative_count]
    chosen: dict[str, EvidenceItem] = {
        task.key: to_evidence_item(task, representative=True) for task in representative
    }
    for task in sorted(tasks, key=lambda task: (task.created_at, task.key), reverse=True):
        if len(chosen) >= limit:
            break
        chosen.setdefault(task.key, to_evidence_item(task))
    return tuple(
        sorted(
            chosen.values(),
            key=lambda item: (
                not item.representative,
                -(item.created_at.timestamp() if item.created_at else 0.0),
            ),
        )
    )
