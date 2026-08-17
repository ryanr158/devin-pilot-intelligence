"""CLI surface: the terminal path through the same service the API uses."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from devin_pilot import cli
from devin_pilot.models.report import AnalysisReport
from devin_pilot.models.source import SourceDataset
from devin_pilot.service import PilotIntelligenceService

runner = CliRunner()


@pytest.fixture()
def cli_service(
    monkeypatch: pytest.MonkeyPatch, service: PilotIntelligenceService
) -> Iterator[PilotIntelligenceService]:
    monkeypatch.setattr(cli, "_service", lambda: service)
    yield service


@pytest.fixture()
def stored(cli_service: PilotIntelligenceService, dataset: SourceDataset) -> AnalysisReport:
    return cli_service.analyze_dataset(dataset)


def test_version() -> None:
    result = runner.invoke(cli.app, ["version"])
    assert result.exit_code == 0
    assert "devin-pilot-intelligence" in result.stdout


def test_show_renders_the_stored_analysis(stored: AnalysisReport) -> None:
    result = runner.invoke(cli.app, ["show", stored.id, "--top", "3"])

    assert result.exit_code == 0
    assert stored.organization in result.stdout
    assert "Suitability" in result.stdout or "suitability" in result.stdout


def test_show_without_an_analysis_explains_what_to_run(
    cli_service: PilotIntelligenceService,
) -> None:
    result = runner.invoke(cli.app, ["show"])

    assert result.exit_code == 1
    assert "devin-pilot analyze" in result.stdout


def test_show_with_an_unknown_id_fails_cleanly(stored: AnalysisReport) -> None:
    result = runner.invoke(cli.app, ["show", "analysis-missing"])

    assert result.exit_code == 1
    assert "Error:" in result.stdout


def test_list_shows_stored_analyses(stored: AnalysisReport) -> None:
    result = runner.invoke(cli.app, ["list"])

    assert result.exit_code == 0
    assert "Stored analyses" in result.stdout
    assert str(stored.summary.tasks_mined) in result.stdout


def test_list_is_empty_before_any_analysis(cli_service: PilotIntelligenceService) -> None:
    result = runner.invoke(cli.app, ["list"])

    assert result.exit_code == 0
    assert "No analyses stored yet" in result.stdout


def test_opportunity_explains_the_score(stored: AnalysisReport) -> None:
    top = stored.opportunities[0]
    result = runner.invoke(cli.app, ["opportunity", top.id, "--analysis", stored.id])

    assert result.exit_code == 0
    assert top.name in result.stdout


def test_opportunity_with_an_unknown_id_fails_cleanly(stored: AnalysisReport) -> None:
    result = runner.invoke(cli.app, ["opportunity", "opp-missing", "--analysis", stored.id])

    assert result.exit_code == 1
    assert "not in analysis" in result.stdout


def test_experiment_labels_its_output_as_simulated(stored: AnalysisReport) -> None:
    pilot = next(item for item in stored.opportunities if item.pilot is not None)
    result = runner.invoke(
        cli.app, ["experiment", pilot.id, "--analysis", stored.id]
    )

    assert result.exit_code == 0
    assert "simulated" in result.stdout.lower()


def test_experiments_lists_stored_runs_and_reprints_one(stored: AnalysisReport) -> None:
    pilot = next(item for item in stored.opportunities if item.pilot is not None)
    runner.invoke(cli.app, ["experiment", pilot.id, "--analysis", stored.id])

    listed = runner.invoke(cli.app, ["experiments", "--analysis", stored.id])
    assert listed.exit_code == 0
    assert "Experiment runs" in listed.stdout

    run = cli._service().list_experiments(stored.id)[0]
    reprinted = runner.invoke(cli.app, ["experiments", run.id])
    assert reprinted.exit_code == 0
    assert "simulated" in reprinted.stdout.lower()


def test_experiment_refuses_human_led_work(stored: AnalysisReport) -> None:
    result = runner.invoke(
        cli.app, ["experiment", stored.human_led[0].id, "--analysis", stored.id]
    )

    assert result.exit_code == 1
    assert "Error:" in result.stdout


def test_export_writes_report_json(stored: AnalysisReport, tmp_path: Path) -> None:
    target = tmp_path / "report.json"
    result = runner.invoke(cli.app, ["export", str(target), "--analysis", stored.id])

    assert result.exit_code == 0
    payload = json.loads(target.read_text())
    assert payload["id"] == stored.id
    assert "tasks" not in payload

    with_tasks = tmp_path / "full.json"
    runner.invoke(
        cli.app, ["export", str(with_tasks), "--analysis", stored.id, "--include-tasks"]
    )
    assert json.loads(with_tasks.read_text())["tasks"]


def test_analyze_demo_runs_end_to_end_without_credentials(
    cli_service: PilotIntelligenceService,
) -> None:
    result = runner.invoke(cli.app, ["analyze", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["opportunities"]
    assert payload["summary"]["pull_requests_analyzed"] > 0


def test_analyze_against_github_without_a_token_fails_cleanly(
    cli_service: PilotIntelligenceService,
) -> None:
    result = runner.invoke(cli.app, ["analyze", "acme", "--source", "github"])

    assert result.exit_code == 1
    assert "GITHUB_TOKEN" in result.stdout
