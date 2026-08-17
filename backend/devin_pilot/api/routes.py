"""HTTP routes.

The report is the single source of truth the dashboard renders, so most endpoints are
thin: they fetch or create a report and return it. Mined tasks are deliberately excluded
from the report payload (there can be thousands) and served separately for the evidence
explorer.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status

from devin_pilot import __version__
from devin_pilot.api.dependencies import get_app_settings, get_service
from devin_pilot.api.schemas import (
    AnalyzeRequest,
    ExperimentRequest,
    HealthResponse,
    RepositoryListResponse,
    TaskListResponse,
)
from devin_pilot.config import Settings
from devin_pilot.errors import (
    AnalysisError,
    ConfigurationError,
    ExperimentError,
    SourceError,
    StorageError,
)
from devin_pilot.experiments.executor import MockAgentExecutor
from devin_pilot.models.opportunity import ExperimentRun, Opportunity
from devin_pilot.models.report import AnalysisReport, AnalysisSummaryRow
from devin_pilot.service import PilotIntelligenceService

router = APIRouter(prefix="/api")

ServiceDep = Annotated[PilotIntelligenceService, Depends(get_service)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]

REPORT_EXCLUDE = {"tasks"}


@router.get("/health", response_model=HealthResponse)
def health(settings: SettingsDep) -> HealthResponse:
    return HealthResponse(
        version=__version__,
        environment=settings.environment,
        github_token_present=settings.has_github_token,
        llm_enrichment_enabled=settings.llm.enabled,
    )


@router.get("/sources/{source}/repositories", response_model=RepositoryListResponse)
def list_repositories(
    source: str, organization: str, service: ServiceDep
) -> RepositoryListResponse:
    try:
        names = service.list_repositories(source, organization)
    except ConfigurationError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    except SourceError as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(error)) from error
    return RepositoryListResponse(organization=organization, source=source, repositories=names)


@router.get("/analyses", response_model=list[AnalysisSummaryRow])
def list_analyses(
    service: ServiceDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[AnalysisSummaryRow]:
    return list(service.list_analyses(limit))


@router.post(
    "/analyses",
    response_model=AnalysisReport,
    response_model_exclude=REPORT_EXCLUDE,
    status_code=status.HTTP_201_CREATED,
)
def create_analysis(
    payload: Annotated[AnalyzeRequest, Body()], service: ServiceDep
) -> AnalysisReport:
    try:
        return service.analyze(
            payload.organization, payload.source, payload.repositories or None
        )
    except ConfigurationError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    except SourceError as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(error)) from error
    except AnalysisError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error


@router.get(
    "/analyses/current",
    response_model=AnalysisReport,
    response_model_exclude=REPORT_EXCLUDE,
)
def current_analysis(service: ServiceDep) -> AnalysisReport:
    """Return the newest analysis, seeding the demo analysis on a cold start."""
    try:
        return service.ensure_demo_analysis()
    except AnalysisError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error


@router.get(
    "/analyses/{analysis_id}",
    response_model=AnalysisReport,
    response_model_exclude=REPORT_EXCLUDE,
)
def get_analysis(analysis_id: str, service: ServiceDep) -> AnalysisReport:
    try:
        return service.get_analysis(analysis_id)
    except StorageError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error


@router.delete("/analyses/{analysis_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_analysis(analysis_id: str, service: ServiceDep) -> None:
    try:
        service.delete_analysis(analysis_id)
    except StorageError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error


@router.get("/analyses/{analysis_id}/opportunities", response_model=list[Opportunity])
def list_opportunities(
    analysis_id: str,
    service: ServiceDep,
    include_human_led: bool = False,
) -> list[Opportunity]:
    try:
        report = service.get_analysis(analysis_id)
    except StorageError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    if include_human_led:
        return list(report.opportunities) + list(report.human_led)
    return list(report.opportunities)


@router.get(
    "/analyses/{analysis_id}/opportunities/{opportunity_id}", response_model=Opportunity
)
def get_opportunity(analysis_id: str, opportunity_id: str, service: ServiceDep) -> Opportunity:
    try:
        return service.opportunity(analysis_id, opportunity_id)
    except StorageError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error


@router.get("/analyses/{analysis_id}/tasks", response_model=TaskListResponse)
def list_tasks(
    analysis_id: str,
    service: ServiceDep,
    pattern_id: str | None = None,
    repository: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> TaskListResponse:
    """Mined tasks behind an analysis, optionally narrowed to one pattern or repository."""
    try:
        report = service.get_analysis(analysis_id)
    except StorageError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error

    keys: set[str] | None = None
    if pattern_id is not None:
        pattern = report.pattern(pattern_id)
        if pattern is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, f"Pattern '{pattern_id}' is not in this analysis."
            )
        keys = set(pattern.task_keys)

    selected = [
        task
        for task in report.tasks
        if (keys is None or task.key in keys)
        and (repository is None or task.repository == repository)
    ]
    selected.sort(key=lambda task: task.created_at, reverse=True)
    return TaskListResponse(
        analysis_id=analysis_id, total=len(selected), tasks=tuple(selected[:limit])
    )


@router.post(
    "/analyses/{analysis_id}/opportunities/{opportunity_id}/experiments",
    response_model=ExperimentRun,
    status_code=status.HTTP_201_CREATED,
)
def run_experiment(
    analysis_id: str,
    opportunity_id: str,
    service: ServiceDep,
    payload: Annotated[ExperimentRequest, Body()] = ExperimentRequest(),
) -> ExperimentRun:
    """Run the pilot tasks through an executor.

    Only the simulator is bundled; its results are flagged ``is_simulated`` end to end so
    the UI can never present them as real Devin performance.
    """
    executor = MockAgentExecutor(difficulty_bias=payload.difficulty_bias)
    try:
        return service.run_experiment(analysis_id, opportunity_id, executor)
    except StorageError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except ExperimentError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error


@router.get("/analyses/{analysis_id}/experiments", response_model=list[ExperimentRun])
def list_experiments(
    analysis_id: str, service: ServiceDep, opportunity_id: str | None = None
) -> list[ExperimentRun]:
    return list(service.list_experiments(analysis_id, opportunity_id))


@router.get("/experiments/{experiment_id}", response_model=ExperimentRun)
def get_experiment(experiment_id: str, service: ServiceDep) -> ExperimentRun:
    try:
        return service.get_experiment(experiment_id)
    except StorageError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
