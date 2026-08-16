"""Running a pilot as an experiment and comparing prediction with reality.

The value of this loop is calibration: a suitability score is only worth trusting if
someone checks it against what the agent actually did. The comparison therefore keeps
three things strictly apart:

* historical evidence (what humans did),
* prediction (what the model expects an agent to do),
* observation (what the executor actually did, and whether it was simulated).
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import datetime, timezone

from devin_pilot.analysis.metrics import median, optional_median
from devin_pilot.errors import ExperimentError
from devin_pilot.experiments.executor import AgentExecutor, AgentTaskRequest, MockAgentExecutor
from devin_pilot.logging_config import get_logger
from devin_pilot.models.opportunity import (
    ExperimentOutcome,
    ExperimentRun,
    ExperimentTaskResult,
    Opportunity,
    PredictionComparison,
)
from devin_pilot.models.source import Repository

logger = get_logger(__name__)

SIMULATED_DISCLAIMER = (
    "Results were produced by a simulated executor and are NOT evidence of real "
    "agent performance."
)
MEASURED_DISCLAIMER = (
    "Results were produced by a real executor and reflect one small sample; they are "
    "not a general claim about agent performance."
)


def predicted_completion_rate(suitability: float) -> float:
    """Map a suitability score onto an expected completion rate.

    The mapping is intentionally conservative and linear: a 100 does not promise
    certainty, and a 0 does not promise failure. It is a *stated* prediction so it can
    be falsified by the experiment rather than quietly adjusted afterwards.
    """
    return round(min(0.95, max(0.05, 0.15 + 0.008 * suitability)), 4)


class ExperimentRunner:
    """Executes the pilot tasks of an opportunity through an :class:`AgentExecutor`."""

    def __init__(self, executor: AgentExecutor | None = None) -> None:
        self._executor: AgentExecutor = executor or MockAgentExecutor()

    @property
    def executor_name(self) -> str:
        return self._executor.name

    def run(
        self,
        analysis_id: str,
        opportunity: Opportunity,
        repositories: Sequence[Repository] = (),
    ) -> ExperimentRun:
        plan = opportunity.pilot
        if plan is None or not plan.tasks:
            raise ExperimentError(
                f"Opportunity '{opportunity.id}' has no pilot plan to run. Only "
                "opportunities recommended for a pilot carry executable tasks."
            )

        repository = next(
            (repo for repo in repositories if repo.name == plan.repository), None
        )
        has_ci = repository.infrastructure.has_ci if repository else True
        has_tests = repository.infrastructure.has_tests if repository else True

        started_at = datetime.now(tz=timezone.utc)
        results: list[ExperimentTaskResult] = []
        for task in plan.tasks:
            request = AgentTaskRequest(
                title=task.title,
                instructions=task.rationale,
                repository=plan.repository,
                modelled_on=task.modelled_on,
                expected_files_changed=task.expected_files_changed,
                expected_hours=task.expected_hours,
                verification=plan.verification_method,
                has_ci=has_ci,
                has_tests=has_tests,
                metadata={"opportunity": opportunity.id, "category": opportunity.category.value},
            )
            logger.info("running experiment task %s via %s", task.title, self._executor.name)
            results.append(self._executor.run_task(request))

        finished_at = datetime.now(tz=timezone.utc)
        run_id = hashlib.sha256(
            f"{analysis_id}|{opportunity.id}|{self._executor.name}|{started_at.isoformat()}".encode()
        ).hexdigest()[:12]
        simulated = self._executor.is_simulated
        return ExperimentRun(
            id=f"exp-{run_id}",
            analysis_id=analysis_id,
            opportunity_id=opportunity.id,
            executor=self._executor.name,
            is_simulated=simulated,
            started_at=started_at,
            finished_at=finished_at,
            results=tuple(results),
            comparison=compare(opportunity, results, simulated=simulated),
            disclaimer=SIMULATED_DISCLAIMER if simulated else MEASURED_DISCLAIMER,
        )


def compare(
    opportunity: Opportunity,
    results: Sequence[ExperimentTaskResult],
    *,
    simulated: bool = True,
) -> PredictionComparison:
    """Contrast what the model predicted with what the executor produced."""
    plan = opportunity.pilot
    predicted_rate = predicted_completion_rate(opportunity.suitability.score)
    predicted_files = (
        median([float(task.expected_files_changed) for task in plan.tasks]) if plan else 0.0
    )
    predicted_minutes = (
        median([task.expected_hours * 60.0 for task in plan.tasks]) if plan else 0.0
    )

    completed = sum(1 for result in results if result.outcome is ExperimentOutcome.COMPLETED)
    observed_rate = round(completed / len(results), 4) if results else 0.0
    observed_files = optional_median([result.files_changed for result in results])
    observed_minutes = optional_median([result.duration_minutes for result in results])

    rate_error = round(observed_rate - predicted_rate, 4)
    notes: list[str] = []
    if simulated:
        notes.append(
            "Observed values come from a simulated executor: they validate the "
            "measurement loop, not the agent."
        )
    if len(results) < 3:
        notes.append(
            f"Only {len(results)} task(s) were run; the observed rate has a very wide "
            "confidence interval."
        )
    if abs(rate_error) >= 0.34:
        notes.append(
            "Prediction missed by more than a third: revisit the suitability weights or "
            "the pilot task selection before scaling this pattern."
        )
    for result in results:
        if result.failure_reason:
            notes.append(f"{result.task_title}: {result.failure_reason}")

    accuracy = "unknown"
    if results:
        distance = abs(rate_error)
        accuracy = "close" if distance <= 0.17 else "fair" if distance <= 0.34 else "poor"

    return PredictionComparison(
        predicted_suitability=opportunity.suitability.score,
        predicted_completion_rate=predicted_rate,
        predicted_median_files=round(predicted_files, 2),
        predicted_median_minutes=round(predicted_minutes, 1),
        observed_completion_rate=observed_rate,
        observed_median_files=observed_files,
        observed_median_minutes=observed_minutes,
        completion_rate_error=rate_error,
        files_error=(
            round(observed_files - predicted_files, 2) if observed_files is not None else None
        ),
        minutes_error=(
            round(observed_minutes - predicted_minutes, 1)
            if observed_minutes is not None
            else None
        ),
        prediction_accuracy=accuracy,
        notes=tuple(dict.fromkeys(notes)),
    )
