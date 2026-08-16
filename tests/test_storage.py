"""Persistence: reports and datasets must survive a round trip unchanged."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from devin_pilot.errors import StorageError
from devin_pilot.experiments.runner import ExperimentRunner
from devin_pilot.models.report import AnalysisReport
from devin_pilot.models.source import SourceDataset
from devin_pilot.storage.store import AnalysisStore


def test_report_and_dataset_round_trip(
    store: AnalysisStore, report: AnalysisReport, dataset: SourceDataset
) -> None:
    store.save_analysis(report, dataset)

    assert store.get_analysis(report.id) == report
    assert store.get_dataset(report.id) == dataset
    assert store.latest_analysis() == report


def test_listing_returns_index_rows_newest_first(
    store: AnalysisStore, report: AnalysisReport, dataset: SourceDataset
) -> None:
    older = report.model_copy(
        update={
            "id": "analysis-older",
            "created_at": report.created_at - timedelta(days=1),
        }
    )
    store.save_analysis(older, dataset)
    store.save_analysis(report, dataset)

    rows = store.list_analyses()
    assert [row.id for row in rows] == [report.id, older.id]
    row = rows[0]
    assert row.organization == report.organization
    assert row.source == report.summary.source.value
    assert row.tasks_mined == report.summary.tasks_mined
    assert row.created_at.tzinfo is not None


def test_saving_the_same_analysis_twice_overwrites_rather_than_duplicates(
    store: AnalysisStore, report: AnalysisReport, dataset: SourceDataset
) -> None:
    store.save_analysis(report, dataset)
    store.save_analysis(report, dataset)

    assert len(store.list_analyses()) == 1


def test_experiments_are_stored_against_their_analysis(
    store: AnalysisStore, report: AnalysisReport, dataset: SourceDataset
) -> None:
    store.save_analysis(report, dataset)
    opportunity = next(o for o in report.opportunities if o.pilot is not None)
    run = ExperimentRunner().run(report.id, opportunity)
    store.save_experiment(run)

    assert store.get_experiment(run.id) == run
    assert store.list_experiments(analysis_id=report.id) == (run,)
    assert store.list_experiments(opportunity_id=opportunity.id) == (run,)
    assert store.list_experiments(opportunity_id="opp-does-not-exist") == ()


def test_deleting_an_analysis_removes_its_experiments(
    store: AnalysisStore, report: AnalysisReport, dataset: SourceDataset
) -> None:
    store.save_analysis(report, dataset)
    opportunity = next(o for o in report.opportunities if o.pilot is not None)
    store.save_experiment(ExperimentRunner().run(report.id, opportunity))

    store.delete_analysis(report.id)

    assert store.list_analyses() == ()
    assert store.list_experiments(analysis_id=report.id) == ()
    with pytest.raises(StorageError):
        store.get_analysis(report.id)


def test_missing_records_raise_storage_errors(store: AnalysisStore) -> None:
    assert store.latest_analysis() is None
    with pytest.raises(StorageError):
        store.get_analysis("analysis-missing")
    with pytest.raises(StorageError):
        store.get_dataset("analysis-missing")
    with pytest.raises(StorageError):
        store.get_experiment("experiment-missing")


def test_records_written_by_an_older_schema_are_rejected_not_coerced(
    engine: Engine, store: AnalysisStore, report: AnalysisReport, dataset: SourceDataset
) -> None:
    store.save_analysis(report, dataset)
    stale = json.dumps({"id": report.id, "unexpected_field": True})
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE analyses SET report_json = :payload WHERE id = :id"),
            {"payload": stale, "id": report.id},
        )

    with pytest.raises(StorageError):
        store.get_analysis(report.id)
