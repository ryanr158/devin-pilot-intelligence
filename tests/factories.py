"""Explicit, hand-built activity fixtures.

Kept separate from ``conftest`` so tests can import them directly and so each helper
documents exactly which engineering characteristics it fabricates.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from devin_pilot.models.source import (
    CIStatus,
    PullRequest,
    PullRequestCommit,
    PullRequestFile,
    Repository,
    RepositoryInfrastructure,
    Review,
    ReviewState,
    SourceDataset,
    SourceKind,
)

NOW = datetime(2025, 6, 1, tzinfo=timezone.utc)


def make_pull_request(
    number: int,
    *,
    repository: str = "repo-a",
    title: str = "chore(deps): bump lodash from 4.17.20 to 4.17.21",
    body: str = "Automated dependency update produced by the bot.",
    author: str = "dependabot[bot]",
    files: tuple[str, ...] = ("package.json", "package-lock.json"),
    additions: int = 12,
    deletions: int = 8,
    commits: int = 1,
    reviewers: tuple[str, ...] = ("a.rivera",),
    review_cycles: int = 1,
    changes_requested: bool = False,
    ci: CIStatus = CIStatus.SUCCESS,
    merged: bool = True,
    reverted: bool = False,
    labels: tuple[str, ...] = ("dependencies",),
    linked_issue: int | None = None,
    created_at: datetime | None = None,
    hours_to_merge: float = 6.0,
) -> PullRequest:
    """Build a pull request with explicit, inspectable characteristics."""
    created = created_at or NOW - timedelta(days=number)
    merged_at = created + timedelta(hours=hours_to_merge) if merged else None
    reviews = []
    for index in range(review_cycles):
        for reviewer in reviewers:
            reviews.append(
                Review(
                    id=f"{repository}-{number}-review-{index}-{reviewer}",
                    author=reviewer,
                    state=(
                        ReviewState.CHANGES_REQUESTED
                        if changes_requested and index == 0
                        else ReviewState.APPROVED
                    ),
                    submitted_at=created + timedelta(hours=1 + index * 6),
                )
            )
    return PullRequest(
        id=f"{repository}#{number}",
        repository=repository,
        number=number,
        title=title,
        body=body,
        author=author,
        author_is_bot=author.endswith("[bot]"),
        created_at=created,
        closed_at=merged_at or created + timedelta(hours=hours_to_merge),
        merged_at=merged_at,
        first_review_at=reviews[0].submitted_at if reviews else None,
        url=f"https://github.com/acme/{repository}/pull/{number}",
        source=SourceKind.SYNTHETIC,
        labels=labels,
        additions=additions,
        deletions=deletions,
        changed_files=tuple(
            PullRequestFile(
                path=path,
                additions=max(1, additions // len(files)),
                deletions=max(0, deletions // len(files)),
                status="modified",
            )
            for path in files
        ),
        commits=tuple(
            PullRequestCommit(
                sha=f"c{number}-{index}",
                author=author,
                committed_at=created + timedelta(hours=index),
                message=f"work {index}",
            )
            for index in range(commits)
        ),
        reviews=tuple(reviews),
        comments=(),
        ci_status=ci,
        ci_run_count=1 if ci is CIStatus.SUCCESS else 2,
        ci_first_attempt_passed=ci is CIStatus.SUCCESS,
        linked_issue_number=linked_issue,
        was_reverted=reverted,
    )


def make_dataset(
    pull_requests: tuple[PullRequest, ...], *, repository: Repository
) -> SourceDataset:
    return SourceDataset(
        organization="acme",
        collected_at=NOW,
        source=SourceKind.SYNTHETIC,
        repositories=(repository,),
        pull_requests=pull_requests,
    )


def make_repository(
    name: str = "repo-a",
    *,
    has_ci: bool = True,
    has_tests: bool = True,
    has_lint_config: bool = True,
    has_type_checking: bool = True,
    has_setup_docs: bool = True,
    has_containerization: bool = True,
) -> Repository:
    return Repository(
        id=f"acme/{name}",
        name=name,
        full_name=f"acme/{name}",
        description="Test repository",
        primary_language="Python",
        created_at=NOW - timedelta(days=800),
        pushed_at=NOW,
        infrastructure=RepositoryInfrastructure(
            has_ci=has_ci,
            has_tests=has_tests,
            has_lint_config=has_lint_config,
            has_type_checking=has_type_checking,
            has_setup_docs=has_setup_docs,
            has_dependency_manifest=True,
            has_containerization=has_containerization,
            test_file_ratio=0.25 if has_tests else 0.0,
        ),
    )
