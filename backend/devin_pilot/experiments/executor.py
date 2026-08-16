"""The agent executor seam.

An opportunity is a hypothesis. Running it is a separate concern, and it is the part
that must be swappable: today a simulator, tomorrow a real Devin session, a local
agent, or a human baseline. Everything downstream depends only on
:class:`AgentExecutor`.

Nothing in this package produces real evidence of agent performance. The bundled
:class:`MockAgentExecutor` is explicitly a *simulator*: every result it returns is
flagged ``is_simulated=True`` and carries a disclaimer, so simulated numbers can never
be mistaken for measured ones.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from devin_pilot.models.opportunity import ExperimentOutcome, ExperimentTaskResult


@dataclass(frozen=True)
class AgentTaskRequest:
    """A single unit of work handed to an executor."""

    title: str
    instructions: str
    repository: str
    modelled_on: str
    expected_files_changed: int = 0
    expected_hours: float = 0.0
    verification: tuple[str, ...] = ()
    has_ci: bool = True
    has_tests: bool = True
    metadata: dict[str, str] = field(default_factory=dict)


@runtime_checkable
class AgentExecutor(Protocol):
    """Anything that can attempt an engineering task.

    A real implementation would create a Devin session (or invoke another agent),
    poll it, and map its terminal state onto :class:`ExperimentTaskResult`.
    """

    name: str
    is_simulated: bool

    def run_task(self, request: AgentTaskRequest) -> ExperimentTaskResult: ...


class MockAgentExecutor:
    """A deterministic simulator used for demos and tests.

    The simulation is driven by *task-level* properties only -- size, verification
    availability, and how well the task is specified -- and never by the suitability
    score. That separation is deliberate: if the simulator read the score it was being
    compared against, the prediction-versus-reality comparison would be a tautology.
    Even so, the comparison this executor feeds is a demonstration of the measurement
    loop, not evidence about Devin.
    """

    name = "mock-simulator"
    is_simulated = True

    def __init__(self, seed: int = 20240517, difficulty_bias: float = 0.0) -> None:
        self._seed = seed
        self._bias = difficulty_bias

    def run_task(self, request: AgentTaskRequest) -> ExperimentTaskResult:
        rng = random.Random(f"{self._seed}:{request.modelled_on}:{request.title}")

        # Bigger diffs and unverifiable repositories are where agents actually
        # struggle; both are observable before the run.
        size_penalty = min(0.45, request.expected_files_changed / 60.0)
        verification_penalty = 0.0 if request.has_ci else 0.2
        test_penalty = 0.0 if request.has_tests else 0.15
        specification_penalty = 0.0 if len(request.instructions) >= 120 else 0.1
        success_probability = max(
            0.05,
            min(
                0.95,
                0.9 - size_penalty - verification_penalty - test_penalty
                - specification_penalty - self._bias,
            ),
        )

        roll = rng.random()
        log: list[str] = [
            f"[simulated] cloned {request.repository} and ran setup",
            f"[simulated] planned change for '{request.title}'",
        ]
        interventions = 0
        if roll <= success_probability:
            outcome = ExperimentOutcome.COMPLETED
            tests_passed = request.has_tests
            lint_passed = True
            log.append("[simulated] implemented change and ran verification")
            if request.has_ci:
                log.append("[simulated] CI green")
            failure_reason = None
        elif roll <= success_probability + (1.0 - success_probability) * 0.6:
            outcome = ExperimentOutcome.PARTIAL
            tests_passed = False
            lint_passed = True
            interventions = 1
            log.append("[simulated] change compiles but one check failed")
            failure_reason = "Required a human to finish verification"
        else:
            outcome = ExperimentOutcome.FAILED
            tests_passed = False
            lint_passed = False
            interventions = 2
            log.append("[simulated] agent could not converge on a passing change")
            failure_reason = (
                "Task required context not present in the repository"
                if request.has_ci
                else "No CI signal: agent could not verify its change"
            )

        spread = rng.uniform(0.6, 1.6)
        minutes = max(4.0, request.expected_hours * 60.0 * 0.35 * spread)
        files = max(
            1,
            int(round(request.expected_files_changed * rng.uniform(0.7, 1.3)))
            if request.expected_files_changed
            else 1,
        )
        return ExperimentTaskResult(
            task_title=request.title,
            modelled_on=request.modelled_on,
            outcome=outcome,
            executor=self.name,
            is_simulated=True,
            duration_minutes=round(minutes, 1),
            files_changed=files,
            tests_passed=tests_passed,
            lint_passed=lint_passed,
            human_interventions=interventions,
            log=tuple(log),
            failure_reason=failure_reason,
        )
