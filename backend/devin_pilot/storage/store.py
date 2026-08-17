"""Persistence for analyses and experiments."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from devin_pilot.errors import StorageError
from devin_pilot.logging_config import get_logger
from devin_pilot.models.opportunity import ExperimentRun
from devin_pilot.models.report import AnalysisReport, AnalysisSummaryRow
from devin_pilot.models.source import SourceDataset
from devin_pilot.storage.database import (
    AnalysisRecord,
    ExperimentRecord,
    create_db_engine,
    create_session_factory,
    session_scope,
)

logger = get_logger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)


class AnalysisStore:
    """Stores analyses (with the dataset they were derived from) and experiment runs.

    Keeping the dataset alongside the report is what makes the evidence explorer and
    re-runs possible without re-hitting GitHub, and it is why an analysis can be
    replayed exactly as it was produced.
    """

    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine or create_db_engine()
        self._factory: sessionmaker[Session] = create_session_factory(self._engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    def save_analysis(self, report: AnalysisReport, dataset: SourceDataset) -> AnalysisReport:
        with session_scope(self._factory) as session:
            existing = session.get(AnalysisRecord, report.id)
            if existing is not None:
                session.delete(existing)
                session.flush()
            session.add(
                AnalysisRecord(
                    id=report.id,
                    organization=report.organization,
                    source=report.summary.source.value,
                    created_at=report.created_at,
                    repositories_analyzed=report.summary.repositories_analyzed,
                    pull_requests_analyzed=report.summary.pull_requests_analyzed,
                    tasks_mined=report.summary.tasks_mined,
                    average_suitability=report.summary.average_suitability,
                    report_json=report.model_dump_json(),
                    dataset_json=dataset.model_dump_json(),
                )
            )
        logger.info("saved analysis %s (%s)", report.id, report.organization)
        return report

    def list_analyses(self, limit: int = 50) -> tuple[AnalysisSummaryRow, ...]:
        with session_scope(self._factory) as session:
            rows = session.scalars(
                select(AnalysisRecord).order_by(AnalysisRecord.created_at.desc()).limit(limit)
            ).all()
            return tuple(
                AnalysisSummaryRow(
                    id=row.id,
                    organization=row.organization,
                    source=row.source,
                    created_at=_aware(row.created_at),
                    repositories_analyzed=row.repositories_analyzed,
                    pull_requests_analyzed=row.pull_requests_analyzed,
                    tasks_mined=row.tasks_mined,
                    average_suitability=row.average_suitability,
                )
                for row in rows
            )

    def get_analysis(self, analysis_id: str) -> AnalysisReport:
        with session_scope(self._factory) as session:
            record = session.get(AnalysisRecord, analysis_id)
            if record is None:
                raise StorageError(f"Analysis '{analysis_id}' was not found.")
            return _parse(AnalysisReport, record.report_json, analysis_id)

    def get_dataset(self, analysis_id: str) -> SourceDataset:
        with session_scope(self._factory) as session:
            record = session.get(AnalysisRecord, analysis_id)
            if record is None:
                raise StorageError(f"Analysis '{analysis_id}' was not found.")
            return _parse(SourceDataset, record.dataset_json, analysis_id)

    def latest_analysis(self) -> AnalysisReport | None:
        with session_scope(self._factory) as session:
            record = session.scalars(
                select(AnalysisRecord).order_by(AnalysisRecord.created_at.desc()).limit(1)
            ).first()
            if record is None:
                return None
            return _parse(AnalysisReport, record.report_json, record.id)

    def delete_analysis(self, analysis_id: str) -> None:
        with session_scope(self._factory) as session:
            record = session.get(AnalysisRecord, analysis_id)
            if record is None:
                raise StorageError(f"Analysis '{analysis_id}' was not found.")
            for experiment in session.scalars(
                select(ExperimentRecord).where(ExperimentRecord.analysis_id == analysis_id)
            ).all():
                session.delete(experiment)
            session.delete(record)

    def save_experiment(self, run: ExperimentRun) -> ExperimentRun:
        with session_scope(self._factory) as session:
            session.add(
                ExperimentRecord(
                    id=run.id,
                    analysis_id=run.analysis_id,
                    opportunity_id=run.opportunity_id,
                    executor=run.executor,
                    is_simulated=int(run.is_simulated),
                    started_at=run.started_at,
                    run_json=run.model_dump_json(),
                )
            )
        return run

    def list_experiments(
        self, analysis_id: str | None = None, opportunity_id: str | None = None
    ) -> tuple[ExperimentRun, ...]:
        statement = select(ExperimentRecord).order_by(ExperimentRecord.started_at.desc())
        if analysis_id is not None:
            statement = statement.where(ExperimentRecord.analysis_id == analysis_id)
        if opportunity_id is not None:
            statement = statement.where(ExperimentRecord.opportunity_id == opportunity_id)
        with session_scope(self._factory) as session:
            return tuple(
                _parse(ExperimentRun, row.run_json, row.id)
                for row in session.scalars(statement).all()
            )

    def get_experiment(self, experiment_id: str) -> ExperimentRun:
        with session_scope(self._factory) as session:
            record = session.get(ExperimentRecord, experiment_id)
            if record is None:
                raise StorageError(f"Experiment '{experiment_id}' was not found.")
            return _parse(ExperimentRun, record.run_json, experiment_id)


def _aware(value: datetime) -> datetime:
    """SQLite drops timezone information; restore UTC so responses stay unambiguous."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _parse(model: type[ModelT], payload: str, identifier: str) -> ModelT:
    try:
        return model.model_validate_json(payload)
    except ValidationError as error:
        raise StorageError(
            f"Stored record '{identifier}' is incompatible with the current schema. "
            "Re-run the analysis to regenerate it."
        ) from error
