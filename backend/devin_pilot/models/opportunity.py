"""Scored opportunities, pilot plans and experiment results."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from devin_pilot.models.task import TaskCategory


class Confidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ImpactLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Verdict(str, Enum):
    """What we actually recommend a Deployed Engineer do with this pattern."""

    PILOT_NOW = "pilot_now"
    PILOT_LATER = "pilot_later"
    NEEDS_INVESTMENT = "needs_investment"
    HUMAN_LED = "human_led"


class ScoreComponent(BaseModel):
    """One interpretable term of the suitability score."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str
    label: str
    direction: int = Field(description="+1 for a positive term, -1 for a penalty.")
    weight: float = Field(description="Weight in points of the 0-100 scale.")
    value: float = Field(ge=0.0, le=1.0, description="Normalized 0..1 measurement.")
    contribution: float = Field(description="direction * weight * value, in points.")
    explanation: str
    evidence: tuple[str, ...] = Field(
        default=(), description="Raw measurements behind ``value``."
    )


class SuitabilityScore(BaseModel):
    """A 0-100 agent-suitability score that can be fully reconstructed."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    score: float = Field(ge=0.0, le=100.0)
    positives_total: float = 0.0
    penalties_total: float = 0.0
    max_positive_points: float = 0.0
    components: tuple[ScoreComponent, ...] = ()
    strengths: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    confidence: Confidence = Confidence.LOW
    confidence_reasons: tuple[str, ...] = ()


class EvidenceItem(BaseModel):
    """A single historical task shown in the evidence explorer."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    task_key: str
    repository: str
    number: int
    title: str
    url: str | None = None
    files_changed: int = 0
    churn: int = 0
    commits: int = 0
    reviewers: int = 0
    review_cycles: int = 0
    ci: str = "none"
    merged: bool = False
    hours_to_merge: float | None = None
    estimated_hours: float = 0.0
    created_at: datetime | None = None
    representative: bool = Field(
        default=False, description="True when this task is closest to the pattern centroid."
    )


class PilotTask(BaseModel):
    """A concrete first task proposed for the pilot, modelled on a historical one."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    title: str
    rationale: str
    modelled_on: str = Field(description="Task key of the historical example used.")
    modelled_on_url: str | None = None
    expected_files_changed: int = 0
    expected_hours: float = 0.0
    verification: tuple[str, ...] = ()
    difficulty: str = "low"


class PilotPlan(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    repository: str
    repository_rationale: str
    task_type: str
    tasks: tuple[PilotTask, ...] = ()
    required_tools: tuple[str, ...] = ()
    expected_difficulty: str = "low"
    verification_method: tuple[str, ...] = ()
    success_criteria: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()
    setup_gaps: tuple[str, ...] = ()
    expected_suitability: float = 0.0
    confidence: Confidence = Confidence.LOW


class Opportunity(BaseModel):
    """A ranked, evidence-backed automation opportunity."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    pattern_id: str
    name: str
    summary: str = ""
    category: TaskCategory = TaskCategory.UNCLASSIFIED
    verdict: Verdict = Verdict.PILOT_LATER
    suitability: SuitabilityScore
    priority_score: float = Field(default=0.0, ge=0.0, le=100.0)
    priority_components: tuple[ScoreComponent, ...] = ()
    impact: ImpactLevel = ImpactLevel.LOW
    tasks_per_year: float = 0.0
    estimated_annual_hours: float = 0.0
    automatable_annual_hours: float = 0.0
    repositories: tuple[str, ...] = ()
    evidence_count: int = 0
    evidence: tuple[EvidenceItem, ...] = ()
    pilot: PilotPlan | None = None
    rank: int = 0


class OpportunityRanking(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    high_value: tuple[Opportunity, ...] = ()
    human_led: tuple[Opportunity, ...] = ()

    @property
    def all(self) -> tuple[Opportunity, ...]:
        return self.high_value + self.human_led


class ExperimentOutcome(str, Enum):
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    NOT_RUN = "not_run"


class ExperimentTaskResult(BaseModel):
    """Observed result of an agent attempt. Never populated from predictions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    task_title: str
    modelled_on: str
    outcome: ExperimentOutcome = ExperimentOutcome.NOT_RUN
    executor: str = "unknown"
    is_simulated: bool = True
    duration_minutes: float | None = None
    files_changed: int | None = None
    tests_passed: bool | None = None
    lint_passed: bool | None = None
    human_interventions: int | None = None
    log: tuple[str, ...] = ()
    failure_reason: str | None = None


class PredictionComparison(BaseModel):
    """Predicted suitability vs. observed agent performance."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    predicted_suitability: float
    predicted_completion_rate: float
    predicted_median_files: float
    predicted_median_minutes: float
    observed_completion_rate: float
    observed_median_files: float | None = None
    observed_median_minutes: float | None = None
    completion_rate_error: float = 0.0
    files_error: float | None = None
    minutes_error: float | None = None
    prediction_accuracy: str = "unknown"
    notes: tuple[str, ...] = ()


class ExperimentRun(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    analysis_id: str
    opportunity_id: str
    executor: str
    is_simulated: bool = True
    started_at: datetime
    finished_at: datetime | None = None
    results: tuple[ExperimentTaskResult, ...] = ()
    comparison: PredictionComparison | None = None
    disclaimer: str = (
        "Results were produced by a simulated executor and are NOT evidence of real "
        "agent performance."
    )
