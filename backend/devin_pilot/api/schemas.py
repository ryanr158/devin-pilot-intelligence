"""Request and response models for the HTTP API."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from devin_pilot.models.task import TaskObservation


class AnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization: str = Field(min_length=1, max_length=120)
    source: str = Field(default="demo", pattern="^(demo|github)$")
    repositories: tuple[str, ...] = ()


class ExperimentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    executor: str = Field(
        default="mock",
        pattern="^(mock)$",
        description=(
            "Only the simulator ships with the prototype. A real Devin executor plugs in "
            "behind the same AgentExecutor interface."
        ),
    )
    difficulty_bias: float = Field(
        default=0.0,
        ge=-0.5,
        le=0.5,
        description="Shifts simulated success probability, for exploring miscalibration.",
    )


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = "ok"
    version: str
    environment: str
    github_token_present: bool
    demo_available: bool = True
    llm_enrichment_enabled: bool = False


class RepositoryListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization: str
    source: str
    repositories: tuple[str, ...] = ()


class TaskListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_id: str
    total: int
    tasks: tuple[TaskObservation, ...] = ()
