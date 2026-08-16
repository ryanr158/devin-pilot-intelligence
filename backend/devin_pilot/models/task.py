"""Engineering task models.

A pull request is treated as an observation of an engineering task. Everything in
:class:`TaskFeatures` is *measured* from the pull request, never inferred by a
language model, which is what allows the suitability score to be defended.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class TaskCategory(str, Enum):
    """Seed taxonomy used to label observations.

    This is a *starting point*, not the final answer: patterns are discovered by
    clustering (see :mod:`devin_pilot.analysis.clustering`) and a cluster may split
    a category into several distinct patterns, or be labelled ``UNCLASSIFIED`` and
    still surface as an opportunity if the evidence supports it.
    """

    DEPENDENCY_UPGRADE = "dependency_upgrade"
    BUG_FIX = "bug_fix"
    TEST_COVERAGE = "test_coverage"
    DOCUMENTATION = "documentation"
    API_MIGRATION = "api_migration"
    FRAMEWORK_MIGRATION = "framework_migration"
    REFACTORING = "refactoring"
    CI_FIX = "ci_fix"
    LINT_TYPE_FIX = "lint_type_fix"
    CONFIGURATION = "configuration"
    OBSERVABILITY = "observability"
    PERFORMANCE = "performance"
    SECURITY_FIX = "security_fix"
    FEATURE = "feature"
    INFRASTRUCTURE = "infrastructure"
    DATABASE_MIGRATION = "database_migration"
    ARCHITECTURE = "architecture"
    RELEASE = "release"
    UNCLASSIFIED = "unclassified"


HUMAN_LED_CATEGORIES: frozenset[TaskCategory] = frozenset(
    {TaskCategory.ARCHITECTURE, TaskCategory.FEATURE}
)


class ClassificationMethod(str, Enum):
    """How a task observation got its category."""

    RULES = "rules"
    LLM = "llm"
    CLUSTER_MAJORITY = "cluster_majority"
    UNRESOLVED = "unresolved"


class TaskFeatures(BaseModel):
    """Deterministic, measured features of one engineering task."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # --- size -------------------------------------------------------------
    files_changed: int = 0
    lines_added: int = 0
    lines_deleted: int = 0
    commit_count: int = 0
    directories_touched: int = 0
    max_directory_depth: int = 0
    distinct_file_extensions: int = 0

    # --- duration (hours) -------------------------------------------------
    hours_issue_to_pr: float | None = None
    hours_pr_to_first_review: float | None = None
    hours_pr_to_merge: float | None = None

    # --- collaboration ----------------------------------------------------
    author_count: int = 1
    reviewer_count: int = 0
    human_comment_count: int = 0
    review_cycles: int = 0
    changes_requested_count: int = 0

    # --- reliability ------------------------------------------------------
    ci_present: bool = False
    ci_passed: bool = False
    ci_first_attempt_passed: bool | None = None
    ci_run_count: int = 1
    merged: bool = False
    reverted: bool = False
    touches_tests: bool = False
    test_file_share: float = Field(default=0.0, ge=0.0, le=1.0)

    # --- context ----------------------------------------------------------
    has_linked_issue: bool = False
    description_length: int = 0
    label_count: int = 0
    touches_config_only: bool = False
    touches_dependency_manifest: bool = False
    cross_repository: bool = False

    # --- derived ----------------------------------------------------------
    churn: int = 0
    estimated_engineering_hours: float = Field(
        default=0.0,
        ge=0.0,
        description=(
            "Estimated human hands-on-keyboard hours for this task. Computed by "
            "devin_pilot.analysis.effort from size, commit count and review load -- "
            "never from wall-clock time alone, which is dominated by waiting."
        ),
    )


class TaskObservation(BaseModel):
    """One pull request, normalized into a comparable engineering task."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str = Field(description="Stable identity, e.g. 'payments-service#1842'.")
    repository: str
    number: int
    title: str
    author: str
    created_at: datetime
    merged_at: datetime | None = None
    url: str | None = None
    text: str = Field(default="", description="Normalized text used for similarity.")
    category: TaskCategory = TaskCategory.UNCLASSIFIED
    category_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    classified_by: ClassificationMethod = ClassificationMethod.UNRESOLVED
    matched_signals: tuple[str, ...] = Field(
        default=(),
        description="Concrete signals that produced the category (auditable).",
    )
    features: TaskFeatures = TaskFeatures()


class TaskPatternMetrics(BaseModel):
    """Aggregate, evidence-derived metrics for a discovered task pattern."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    task_count: int = 0
    tasks_per_year: float = 0.0
    observation_window_days: float = 0.0
    repositories: tuple[str, ...] = ()
    distinct_authors: int = 0

    median_files_changed: float = 0.0
    median_churn: float = 0.0
    median_commits: float = 0.0
    p90_files_changed: float = 0.0

    median_hours_to_merge: float | None = None
    median_hours_to_first_review: float | None = None
    median_review_cycles: float = 0.0

    merge_rate: float = 0.0
    revert_rate: float = 0.0
    ci_coverage: float = Field(default=0.0, description="Share of tasks with CI attached.")
    ci_pass_rate: float = 0.0
    ci_first_attempt_pass_rate: float | None = None
    changes_requested_rate: float = 0.0
    test_touch_rate: float = 0.0
    linked_issue_rate: float = 0.0

    title_similarity: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Mean pairwise cosine similarity of task text within the pattern.",
    )
    file_overlap: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Mean Jaccard overlap of touched directories within the pattern.",
    )
    size_dispersion: float = Field(
        default=0.0,
        description="Coefficient of variation of churn; lower means more predictable.",
    )

    estimated_annual_hours: float = 0.0
    median_task_hours: float = 0.0


class TaskPattern(BaseModel):
    """A recurring kind of engineering work, discovered from observations."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    summary: str = ""
    dominant_category: TaskCategory = TaskCategory.UNCLASSIFIED
    category_purity: float = Field(default=0.0, ge=0.0, le=1.0)
    keywords: tuple[str, ...] = ()
    task_keys: tuple[str, ...] = ()
    metrics: TaskPatternMetrics = TaskPatternMetrics()
    named_by: ClassificationMethod = ClassificationMethod.RULES
