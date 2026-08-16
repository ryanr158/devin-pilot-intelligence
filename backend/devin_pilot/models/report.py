"""The top-level analysis report produced for one organization."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from devin_pilot.models.opportunity import Opportunity
from devin_pilot.models.source import SourceKind
from devin_pilot.models.task import TaskCategory, TaskObservation, TaskPattern


class RepositorySummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    primary_language: str | None = None
    pull_requests: int = 0
    issues: int = 0
    contributors: int = 0
    merge_rate: float = 0.0
    ci_pass_rate: float = 0.0
    median_hours_to_merge: float | None = None
    agent_readiness: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Repository infrastructure readiness for autonomous agent work.",
    )
    readiness_gaps: tuple[str, ...] = ()
    top_categories: tuple[tuple[str, int], ...] = ()
    estimated_annual_hours: float = 0.0


class OrganizationSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    organization: str
    source: SourceKind
    repositories_analyzed: int = 0
    pull_requests_analyzed: int = 0
    issues_analyzed: int = 0
    contributors: int = 0
    tasks_mined: int = 0
    patterns_discovered: int = 0
    high_confidence_opportunities: int = 0
    estimated_annual_hours: float = 0.0
    automatable_annual_hours: float = 0.0
    average_suitability: float = 0.0
    window_start: datetime | None = None
    window_end: datetime | None = None
    observation_window_days: float = 0.0
    category_distribution: tuple[tuple[TaskCategory, int], ...] = ()
    repositories: tuple[RepositorySummary, ...] = ()
    data_caveats: tuple[str, ...] = ()


class AnalysisSummaryRow(BaseModel):
    """A one-line index entry for a stored analysis (used by list endpoints)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    organization: str
    source: str
    created_at: datetime
    repositories_analyzed: int = 0
    pull_requests_analyzed: int = 0
    tasks_mined: int = 0
    average_suitability: float = 0.0


class AnalysisReport(BaseModel):
    """Everything the dashboard and the CLI render, in one auditable object."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    created_at: datetime
    organization: str
    summary: OrganizationSummary
    patterns: tuple[TaskPattern, ...] = ()
    tasks: tuple[TaskObservation, ...] = ()
    opportunities: tuple[Opportunity, ...] = ()
    human_led: tuple[Opportunity, ...] = ()
    methodology_version: str = "1.0"
    llm_enrichment_used: bool = False

    def opportunity(self, opportunity_id: str) -> Opportunity | None:
        for candidate in (*self.opportunities, *self.human_led):
            if candidate.id == opportunity_id:
                return candidate
        return None

    def pattern(self, pattern_id: str) -> TaskPattern | None:
        for candidate in self.patterns:
            if candidate.id == pattern_id:
                return candidate
        return None

    def task(self, task_key: str) -> TaskObservation | None:
        for candidate in self.tasks:
            if candidate.key == task_key:
                return candidate
        return None
