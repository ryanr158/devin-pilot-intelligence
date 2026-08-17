"""Turn pull requests into measured engineering tasks.

Everything here is deterministic arithmetic over the source dataset. If a signal is
not observable (for example, whether CI passed on the first attempt in a repository
without CI), the feature stays ``None`` instead of being invented -- the scoring model
then treats it as unknown rather than as a zero.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from devin_pilot.analysis.classification import Classification, RuleClassifier
from devin_pilot.analysis.effort import EffortInputs, estimate_task_hours
from devin_pilot.analysis.text import build_task_text
from devin_pilot.config import AnalysisSettings
from devin_pilot.models.source import CIStatus, Issue, PullRequest, ReviewState
from devin_pilot.models.task import TaskFeatures, TaskObservation

_TEST_PATH_MARKERS = ("test", "spec", "__tests__")
_DEPENDENCY_MANIFESTS = (
    "package.json",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "requirements.txt",
    "go.mod",
    "go.sum",
    "gemfile",
    "gemfile.lock",
    "cargo.toml",
    "cargo.lock",
    "pom.xml",
    "build.gradle",
    "composer.json",
)
_CONFIG_SUFFIXES = (".yml", ".yaml", ".toml", ".ini", ".env", ".properties", ".json", ".cfg")


def _hours_between(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    delta = (end - start).total_seconds() / 3600.0
    return round(delta, 3) if delta >= 0 else None


def _is_test_path(path: str) -> bool:
    lowered = path.lower()
    return any(marker in lowered for marker in _TEST_PATH_MARKERS)


def _review_cycles(pull: PullRequest) -> int:
    """Count distinct rounds of review.

    A round is a group of reviews separated by more than an hour: reviewers on the
    same round comment together, whereas a new round means the author pushed changes
    and asked again.
    """
    human_reviews = sorted(
        (review for review in pull.reviews if not review.is_bot),
        key=lambda review: review.submitted_at,
    )
    if not human_reviews:
        return 0
    cycles = 1
    previous = human_reviews[0].submitted_at
    for review in human_reviews[1:]:
        if (review.submitted_at - previous).total_seconds() > 3600:
            cycles += 1
        previous = review.submitted_at
    return cycles


class FeatureExtractor:
    """Builds :class:`TaskObservation` values from raw pull requests."""

    def __init__(
        self,
        settings: AnalysisSettings,
        classifier: RuleClassifier | None = None,
    ) -> None:
        self._settings = settings
        self._classifier = classifier or RuleClassifier()

    def extract_many(
        self,
        pull_requests: Sequence[PullRequest],
        issues: Iterable[Issue] = (),
    ) -> tuple[TaskObservation, ...]:
        """Extract features for every pull request that is a usable observation."""
        issue_index = {(issue.repository, issue.number): issue for issue in issues}
        reverted = {
            (pull.repository, pull.reverts_pr_number)
            for pull in pull_requests
            if pull.reverts_pr_number is not None
        }
        observations: list[TaskObservation] = []
        for pull in pull_requests:
            if pull.closed_at is None and pull.merged_at is None:
                # Still open: the task is not finished, so its features would be
                # systematically biased (no merge time, incomplete review history).
                continue
            observations.append(
                self.extract(
                    pull,
                    issue=issue_index.get((pull.repository, pull.linked_issue_number or -1)),
                    was_reverted=pull.was_reverted
                    or (pull.repository, pull.number) in reverted,
                )
            )
        return tuple(observations)

    def extract(
        self,
        pull: PullRequest,
        issue: Issue | None = None,
        was_reverted: bool = False,
    ) -> TaskObservation:
        paths = tuple(item.path for item in pull.changed_files)
        additions = pull.additions or sum(item.additions for item in pull.changed_files)
        deletions = pull.deletions or sum(item.deletions for item in pull.changed_files)
        churn = additions + deletions

        directories = {item.directory for item in pull.changed_files}
        extensions = {
            path.rsplit(".", 1)[1].lower() for path in paths if "." in path.rsplit("/", 1)[-1]
        }
        test_paths = [path for path in paths if _is_test_path(path)]

        human_reviewers = {review.author for review in pull.reviews if not review.is_bot}
        human_comments = [comment for comment in pull.comments if not comment.is_bot]
        changes_requested = sum(
            1 for review in pull.reviews if review.state is ReviewState.CHANGES_REQUESTED
        )
        cycles = _review_cycles(pull)

        lowered_paths = [path.lower().rsplit("/", 1)[-1] for path in paths]
        touches_manifest = any(name in _DEPENDENCY_MANIFESTS for name in lowered_paths)
        config_only = bool(paths) and all(
            path.lower().endswith(_CONFIG_SUFFIXES) for path in paths
        )

        commit_authors = {commit.author for commit in pull.commits if commit.author}
        ci_present = pull.ci_status is not CIStatus.NONE

        effort = estimate_task_hours(
            EffortInputs(
                churn=churn,
                files_changed=len(paths),
                commit_count=len(pull.commits),
                review_cycles=cycles,
                changes_requested=changes_requested,
                ci_reruns=max(0, pull.ci_run_count - 1) if ci_present else 0,
                author_is_bot=pull.author_is_bot,
            ),
            self._settings,
        )

        features = TaskFeatures(
            files_changed=len(paths),
            lines_added=additions,
            lines_deleted=deletions,
            commit_count=len(pull.commits),
            directories_touched=len(directories),
            max_directory_depth=max((path.count("/") for path in paths), default=0),
            distinct_file_extensions=len(extensions),
            hours_issue_to_pr=_hours_between(
                issue.created_at if issue else None, pull.created_at
            ),
            hours_pr_to_first_review=_hours_between(pull.created_at, pull.first_review_at),
            hours_pr_to_merge=_hours_between(pull.created_at, pull.merged_at),
            author_count=max(1, len(commit_authors or {pull.author})),
            reviewer_count=len(human_reviewers),
            human_comment_count=len(human_comments),
            review_cycles=cycles,
            changes_requested_count=changes_requested,
            ci_present=ci_present,
            ci_passed=pull.ci_status is CIStatus.SUCCESS,
            ci_first_attempt_passed=pull.ci_first_attempt_passed if ci_present else None,
            ci_run_count=pull.ci_run_count,
            merged=pull.is_merged,
            reverted=was_reverted,
            touches_tests=bool(test_paths),
            test_file_share=round(len(test_paths) / len(paths), 4) if paths else 0.0,
            has_linked_issue=pull.linked_issue_number is not None,
            description_length=len(pull.body),
            label_count=len(pull.labels),
            touches_config_only=config_only,
            touches_dependency_manifest=touches_manifest,
            cross_repository=False,
            churn=churn,
            estimated_engineering_hours=effort.hours,
        )

        classification: Classification = self._classifier.classify(pull)
        return TaskObservation(
            key=f"{pull.repository}#{pull.number}",
            repository=pull.repository,
            number=pull.number,
            title=pull.title,
            author=pull.author,
            created_at=pull.created_at,
            merged_at=pull.merged_at,
            url=pull.url,
            text=build_task_text(pull.title, pull.body, paths, pull.labels),
            category=classification.category,
            category_confidence=classification.confidence,
            classified_by=classification.method,
            matched_signals=classification.signals,
            features=features,
        )
