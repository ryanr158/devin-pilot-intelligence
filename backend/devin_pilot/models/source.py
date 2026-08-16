"""Normalized engineering activity observations.

These models are source-agnostic on purpose. The GitHub integration maps GitHub
API payloads onto them; a future Jira/GitLab integration would map its own
payloads onto the same shapes, and the whole analysis pipeline keeps working.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class SourceKind(str, Enum):
    """Where an observation came from."""

    GITHUB = "github"
    SYNTHETIC = "synthetic"


class CIStatus(str, Enum):
    """Outcome of the automated checks attached to a pull request."""

    SUCCESS = "success"
    FAILURE = "failure"
    NONE = "none"


class ReviewState(str, Enum):
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"
    COMMENTED = "commented"


class _Base(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Contributor(_Base):
    login: str
    name: str | None = None
    is_bot: bool = False


class RepositoryInfrastructure(_Base):
    """Signals about whether an autonomous agent could work in this repository.

    An agent needs to be able to (a) set the repository up, (b) run something that
    tells it whether its change is correct, and (c) get feedback from CI. These
    flags are derived from files present in the repository tree, so they are
    observable rather than guessed.
    """

    has_ci: bool = False
    has_tests: bool = False
    has_lint_config: bool = False
    has_type_checking: bool = False
    has_setup_docs: bool = False
    has_dependency_manifest: bool = False
    has_containerization: bool = False
    test_file_ratio: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Share of source files that look like test files.",
    )

    @property
    def readiness(self) -> float:
        """0..1 readiness of the repository for autonomous agent work."""
        flags = [
            self.has_ci,
            self.has_tests,
            self.has_lint_config,
            self.has_type_checking,
            self.has_setup_docs,
            self.has_dependency_manifest,
            self.has_containerization,
        ]
        weights = [0.25, 0.25, 0.1, 0.1, 0.15, 0.1, 0.05]
        score = sum(w for flag, w in zip(flags, weights, strict=True) if flag)
        return round(min(1.0, score), 4)


class Repository(_Base):
    id: str
    name: str
    full_name: str
    description: str | None = None
    primary_language: str | None = None
    topics: tuple[str, ...] = ()
    default_branch: str = "main"
    is_archived: bool = False
    is_fork: bool = False
    stars: int = 0
    open_issue_count: int = 0
    size_kb: int = 0
    created_at: datetime | None = None
    pushed_at: datetime | None = None
    infrastructure: RepositoryInfrastructure = RepositoryInfrastructure()


class Comment(_Base):
    id: str
    author: str
    created_at: datetime
    body_length: int = 0
    is_bot: bool = False


class Review(_Base):
    id: str
    author: str
    state: ReviewState
    submitted_at: datetime
    is_bot: bool = False


class PullRequestFile(_Base):
    path: str
    additions: int = 0
    deletions: int = 0
    status: str = "modified"

    @property
    def directory(self) -> str:
        parts = self.path.rsplit("/", 1)
        return parts[0] if len(parts) == 2 else ""


class PullRequestCommit(_Base):
    sha: str
    author: str
    committed_at: datetime
    message: str = ""


class Issue(_Base):
    id: str
    repository: str
    number: int
    title: str
    body: str = ""
    author: str
    labels: tuple[str, ...] = ()
    created_at: datetime
    closed_at: datetime | None = None
    comment_count: int = 0
    linked_pr_number: int | None = None


class PullRequest(_Base):
    """A pull request: our primary observation of a completed engineering task."""

    id: str
    repository: str
    number: int
    title: str
    body: str = ""
    author: str
    author_is_bot: bool = False
    labels: tuple[str, ...] = ()
    created_at: datetime
    merged_at: datetime | None = None
    closed_at: datetime | None = None
    first_review_at: datetime | None = None
    ci_status: CIStatus = CIStatus.NONE
    ci_run_count: int = 1
    ci_first_attempt_passed: bool | None = None
    additions: int = 0
    deletions: int = 0
    changed_files: tuple[PullRequestFile, ...] = ()
    commits: tuple[PullRequestCommit, ...] = ()
    reviews: tuple[Review, ...] = ()
    comments: tuple[Comment, ...] = ()
    linked_issue_number: int | None = None
    was_reverted: bool = False
    reverts_pr_number: int | None = None
    source: SourceKind = SourceKind.GITHUB
    url: str | None = None

    @property
    def is_merged(self) -> bool:
        return self.merged_at is not None


class SourceDataset(_Base):
    """Everything collected for one organization in a single ingestion run."""

    organization: str
    collected_at: datetime
    source: SourceKind
    repositories: tuple[Repository, ...] = ()
    pull_requests: tuple[PullRequest, ...] = ()
    issues: tuple[Issue, ...] = ()
    contributors: tuple[Contributor, ...] = ()
    truncated: bool = Field(
        default=False,
        description="True when collection stopped early because of limits or rate limiting.",
    )
    notes: tuple[str, ...] = ()


class Organization(_Base):
    login: str
    name: str | None = None
    description: str | None = None
    repository_count: int = 0
