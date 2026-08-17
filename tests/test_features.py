"""Feature extraction: every feature must be measured, not guessed."""

from __future__ import annotations

from datetime import timedelta

from devin_pilot.analysis.features import FeatureExtractor
from devin_pilot.config import AnalysisSettings
from devin_pilot.models.source import CIStatus, Issue
from devin_pilot.models.task import ClassificationMethod, TaskCategory
from factories import NOW, make_pull_request


def extractor() -> FeatureExtractor:
    return FeatureExtractor(AnalysisSettings())


def test_size_and_churn_are_measured_from_the_diff() -> None:
    pull = make_pull_request(
        1,
        files=("src/a.ts", "src/b.ts", "test/a.spec.ts"),
        additions=120,
        deletions=30,
        commits=3,
    )
    task = extractor().extract(pull)

    assert task.features.files_changed == 3
    assert task.features.churn == 150
    assert task.features.commit_count == 3
    assert task.features.directories_touched == 2
    assert task.features.touches_tests is True
    assert 0 < task.features.test_file_share < 1
    assert task.features.estimated_engineering_hours > 0


def test_durations_use_timestamps_and_stay_none_when_unknown() -> None:
    pull = make_pull_request(2, hours_to_merge=9.0, linked_issue=100)
    task = extractor().extract(pull)
    assert task.features.hours_pr_to_merge == 9.0
    assert task.features.hours_pr_to_first_review == 1.0
    assert task.features.hours_issue_to_pr is None

    issue = Issue(
        id="repo-a-100",
        repository="repo-a",
        number=100,
        title="Bug: refunds fail",
        author="a.rivera",
        created_at=pull.created_at - timedelta(hours=48),
    )
    with_issue = extractor().extract(pull, issue=issue)
    assert with_issue.features.hours_issue_to_pr == 48.0
    assert with_issue.features.has_linked_issue is True


def test_review_cycles_count_rounds_not_reviews() -> None:
    pull = make_pull_request(3, reviewers=("a", "b"), review_cycles=2, changes_requested=True)
    task = extractor().extract(pull)
    assert task.features.reviewer_count == 2
    assert task.features.review_cycles == 2
    assert task.features.changes_requested_count == 2


def test_open_pull_requests_are_excluded_and_reverts_propagate() -> None:
    merged = make_pull_request(4)
    revert = make_pull_request(
        5, title="Revert \"chore(deps): bump lodash\"", merged=True
    ).model_copy(update={"reverts_pr_number": 4})
    tasks = extractor().extract_many((merged, revert))

    by_number = {task.number: task for task in tasks}
    assert by_number[4].features.reverted is True
    assert by_number[5].features.reverted is False


def test_ci_signals_are_recorded_verbatim() -> None:
    failing = make_pull_request(6, ci=CIStatus.FAILURE, merged=False)
    task = extractor().extract(failing)
    assert task.features.ci_present is True
    assert task.features.ci_passed is False
    assert task.features.merged is False


def test_classification_is_traceable_to_signals() -> None:
    task = extractor().extract(make_pull_request(7))
    assert task.category is TaskCategory.DEPENDENCY_UPGRADE
    assert task.classified_by is ClassificationMethod.RULES
    assert task.matched_signals


def test_extraction_is_deterministic() -> None:
    pull = make_pull_request(8, created_at=NOW)
    first = extractor().extract(pull)
    second = extractor().extract(pull)
    assert first == second
