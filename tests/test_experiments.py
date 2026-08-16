"""The execution seam, the bundled simulator, and prediction vs. observation."""

from __future__ import annotations

import pytest

from devin_pilot.errors import ExperimentError
from devin_pilot.experiments.executor import (
    AgentExecutor,
    AgentTaskRequest,
    MockAgentExecutor,
)
from devin_pilot.experiments.runner import (
    SIMULATED_DISCLAIMER,
    ExperimentRunner,
    compare,
    predicted_completion_rate,
)
from devin_pilot.models.opportunity import (
    ExperimentOutcome,
    ExperimentTaskResult,
    Opportunity,
    Verdict,
)
from devin_pilot.models.report import AnalysisReport


def pilot_opportunity(report: AnalysisReport) -> Opportunity:
    for opportunity in report.opportunities:
        if opportunity.pilot is not None and opportunity.pilot.tasks:
            return opportunity
    raise AssertionError("the demo analysis should recommend at least one pilot")


def test_mock_executor_satisfies_the_executor_protocol() -> None:
    executor: AgentExecutor = MockAgentExecutor()
    assert isinstance(executor, AgentExecutor)
    assert executor.is_simulated is True


def test_simulator_results_are_always_labelled_simulated() -> None:
    result = MockAgentExecutor().run_task(
        AgentTaskRequest(
            title="Bump axios to the latest patch release",
            instructions="Update the dependency and make sure the test suite still passes." * 3,
            repository="repo-a",
            modelled_on="repo-a#12",
            expected_files_changed=2,
            expected_hours=0.5,
            verification=("npm test",),
        )
    )

    assert result.is_simulated is True
    assert result.executor == "mock-simulator"
    assert result.log
    assert all(entry.startswith("[simulated]") for entry in result.log)


def test_simulator_is_deterministic_and_sensitive_to_task_difficulty() -> None:
    easy = AgentTaskRequest(
        title="Bump a dependency",
        instructions="Small, well specified change with CI and tests available." * 4,
        repository="repo-a",
        modelled_on="repo-a#1",
        expected_files_changed=2,
        expected_hours=0.4,
        verification=("npm test",),
    )
    hard = AgentTaskRequest(
        title="Rework the billing boundary",
        instructions="Vague.",
        repository="repo-a",
        modelled_on="repo-a#2",
        expected_files_changed=45,
        expected_hours=40.0,
        has_ci=False,
        has_tests=False,
    )
    executor = MockAgentExecutor()

    assert executor.run_task(easy) == executor.run_task(easy)

    easy_result = executor.run_task(easy)
    hard_result = executor.run_task(hard)
    assert easy_result.outcome is ExperimentOutcome.COMPLETED
    assert hard_result.outcome is not ExperimentOutcome.COMPLETED
    assert hard_result.duration_minutes is not None
    assert hard_result.duration_minutes > (easy_result.duration_minutes or 0.0)


def test_predicted_completion_rate_is_monotonic_and_bounded() -> None:
    assert predicted_completion_rate(0.0) < predicted_completion_rate(50.0)
    assert predicted_completion_rate(50.0) < predicted_completion_rate(100.0)
    assert 0.05 <= predicted_completion_rate(0.0) <= 0.95
    assert 0.05 <= predicted_completion_rate(100.0) <= 0.95


def test_runner_produces_one_result_per_pilot_task_with_a_comparison(
    report: AnalysisReport,
) -> None:
    opportunity = pilot_opportunity(report)
    run = ExperimentRunner().run(report.id, opportunity)

    assert run.analysis_id == report.id
    assert run.opportunity_id == opportunity.id
    assert run.is_simulated is True
    assert run.disclaimer == SIMULATED_DISCLAIMER
    assert len(run.results) == len(opportunity.pilot.tasks)  # type: ignore[union-attr]

    comparison = run.comparison
    assert comparison is not None
    assert comparison.predicted_suitability == opportunity.suitability.score
    assert comparison.predicted_completion_rate == predicted_completion_rate(
        opportunity.suitability.score
    )
    assert 0.0 <= comparison.observed_completion_rate <= 1.0
    assert comparison.prediction_accuracy in {"good", "fair", "poor"}
    assert any("simulated" in note.lower() for note in comparison.notes)


def test_comparison_reports_error_between_prediction_and_observation(
    report: AnalysisReport,
) -> None:
    opportunity = pilot_opportunity(report)
    results = tuple(
        ExperimentTaskResult(
            task_title=task.title,
            modelled_on=task.modelled_on,
            outcome=ExperimentOutcome.COMPLETED,
            executor="mock-simulator",
            duration_minutes=30.0,
            files_changed=2,
        )
        for task in opportunity.pilot.tasks  # type: ignore[union-attr]
    )
    comparison = compare(opportunity, results)

    assert comparison.observed_completion_rate == 1.0
    assert comparison.completion_rate_error == round(
        1.0 - comparison.predicted_completion_rate, 4
    )
    assert comparison.observed_median_minutes == 30.0
    assert comparison.observed_median_files == 2.0


def test_human_led_work_cannot_be_experimented_on(report: AnalysisReport) -> None:
    human_led = report.human_led[0]
    assert human_led.verdict is Verdict.HUMAN_LED

    with pytest.raises(ExperimentError):
        ExperimentRunner().run(report.id, human_led)
