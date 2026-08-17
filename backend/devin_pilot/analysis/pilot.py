"""Pilot plan generation.

A ranking is not a recommendation. This module turns the top opportunities into a plan
a Deployed Engineer can execute on Monday: which repository to start in, which three
tasks to hand the agent first, how success will be verified, what could go wrong and
what has to be fixed in the repository before the agent can work unattended.

Nothing here claims the agent *will* succeed -- the plan states predictions and the
verification that would falsify them.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from devin_pilot.analysis.evidence import rank_by_typicality
from devin_pilot.analysis.suitability import PatternContext
from devin_pilot.analysis.text import title_shape
from devin_pilot.config import AnalysisSettings
from devin_pilot.models.opportunity import PilotPlan, PilotTask, SuitabilityScore
from devin_pilot.models.source import Repository
from devin_pilot.models.task import TaskCategory, TaskObservation, TaskPattern

_CATEGORY_TOOLS: dict[TaskCategory, tuple[str, ...]] = {
    TaskCategory.DEPENDENCY_UPGRADE: ("package manager", "test runner", "CI status access"),
    TaskCategory.TEST_COVERAGE: ("test runner", "coverage report", "CI status access"),
    TaskCategory.LINT_TYPE_FIX: ("linter", "type checker", "CI status access"),
    TaskCategory.CI_FIX: ("CI logs access", "test runner", "workflow config write access"),
    TaskCategory.DOCUMENTATION: ("docs build", "repository search"),
    TaskCategory.API_MIGRATION: ("repository-wide search", "test runner", "CI status access"),
    TaskCategory.FRAMEWORK_MIGRATION: ("package manager", "test runner", "CI status access"),
    TaskCategory.CONFIGURATION: ("config validation", "CI status access"),
    TaskCategory.OBSERVABILITY: ("test runner", "metrics/dashboard reference", "CI status access"),
    TaskCategory.BUG_FIX: ("test runner", "issue tracker access", "CI status access"),
    TaskCategory.SECURITY_FIX: ("package manager", "advisory feed", "test runner"),
    TaskCategory.PERFORMANCE: ("benchmark harness", "profiler output", "test runner"),
    TaskCategory.REFACTORING: ("test runner", "repository-wide search", "CI status access"),
    TaskCategory.DATABASE_MIGRATION: ("migration tool", "staging database", "test runner"),
    TaskCategory.RELEASE: ("release tooling", "changelog conventions"),
    TaskCategory.INFRASTRUCTURE: ("infra plan/apply in dry-run", "CI status access"),
}

_CATEGORY_TASK_HINT: dict[TaskCategory, str] = {
    TaskCategory.DEPENDENCY_UPGRADE: (
        "Hand the agent the next queued upgrade of the same shape and let CI gate it."
    ),
    TaskCategory.TEST_COVERAGE: (
        "Point the agent at an uncovered module of similar size and require coverage to rise."
    ),
    TaskCategory.LINT_TYPE_FIX: (
        "Give the agent the current lint/type error list for one package and require a clean run."
    ),
    TaskCategory.CI_FIX: (
        "Give the agent a currently failing job with its logs and require a green rerun."
    ),
    TaskCategory.DOCUMENTATION: (
        "Give the agent one stale document plus the code it documents."
    ),
    TaskCategory.API_MIGRATION: (
        "Give the agent the next remaining call site batch for the same migration."
    ),
}


def _default_tools(category: TaskCategory) -> tuple[str, ...]:
    return _CATEGORY_TOOLS.get(category, ("test runner", "CI status access", "repository search"))


def choose_repository(
    pattern: TaskPattern, context: PatternContext
) -> tuple[Repository | None, str]:
    """Pick the pilot repository: enough volume, and the best tooling to verify work.

    Volume alone is the wrong criterion -- a busy repository with no CI gives the agent
    no way to check itself, which is how pilots fail for reasons unrelated to the agent.
    """
    counts = Counter(task.repository for task in context.tasks)
    if not counts:
        return None, "No repository evidence available for this pattern."
    by_name = {repo.name: repo for repo in context.repositories}
    del pattern

    def rank(name: str) -> tuple[float, float, int]:
        repo = by_name.get(name)
        readiness = repo.infrastructure.readiness if repo else 0.0
        share = counts[name] / sum(counts.values())
        return (round(readiness, 2), round(share, 3), counts[name])

    best_name = max(counts, key=rank)
    repo = by_name.get(best_name)
    readiness = repo.infrastructure.readiness if repo else 0.0
    rationale = (
        f"{best_name} carries {counts[best_name]} of {sum(counts.values())} historical "
        f"instances and is {readiness:.0%} agent-ready, so the agent can verify its own "
        "work there."
    )
    return repo, rationale


def _difficulty(suitability: float, files: float) -> str:
    if suitability >= 75 and files <= 8:
        return "low"
    if suitability >= 60 and files <= 20:
        return "medium"
    return "high"


def _verification_steps(repository: Repository | None, pattern: TaskPattern) -> tuple[str, ...]:
    steps: list[str] = []
    infra = repository.infrastructure if repository else None
    if infra and infra.has_ci:
        steps.append("CI must pass on the agent's branch before human review")
    else:
        steps.append(
            "No CI detected: a human must run the build and tests locally before merge"
        )
    if infra and infra.has_tests:
        steps.append("Existing test suite must stay green")
    if pattern.metrics.test_touch_rate >= 0.3:
        steps.append("New or updated tests must accompany the change, as they historically do")
    if infra and infra.has_lint_config:
        steps.append("Linter must report no new violations")
    if infra and infra.has_type_checking:
        steps.append("Type checker must report no new errors")
    steps.append("A named reviewer signs off, matching the historical review pattern")
    return tuple(steps)


def _pilot_task(
    task: TaskObservation, pattern: TaskPattern, suitability: SuitabilityScore
) -> PilotTask:
    features = task.features
    shape = title_shape(task.title)
    hint = _CATEGORY_TASK_HINT.get(
        pattern.dominant_category,
        "Give the agent an instance of the same shape with its linked issue as context.",
    )
    verification: list[str] = []
    if features.ci_present:
        verification.append("CI green")
    if features.touches_tests:
        verification.append("tests updated and passing")
    verification.append(f"diff stays near {features.files_changed} files")
    return PilotTask(
        title=f"Next instance of: {shape}",
        rationale=(
            f"Modelled on {task.key} ('{task.title}'), which took ~"
            f"{features.estimated_engineering_hours:.1f}h across {features.files_changed} files "
            f"with {features.review_cycles} review cycle(s). {hint}"
        ),
        modelled_on=task.key,
        modelled_on_url=task.url,
        expected_files_changed=features.files_changed,
        expected_hours=round(features.estimated_engineering_hours, 2),
        verification=tuple(verification),
        difficulty=_difficulty(suitability.score, float(features.files_changed)),
    )


def _diverse(candidates: Sequence[TaskObservation], count: int) -> tuple[TaskObservation, ...]:
    """Typical *but distinct* examples.

    Three near-identical PRs make a weak pilot: they prove the agent can do one thing
    once. Preferring distinct title shapes gives the pilot some coverage of the pattern.
    """
    chosen: list[TaskObservation] = []
    seen_shapes: set[str] = set()
    for task in candidates:
        shape = title_shape(task.title)
        if shape in seen_shapes:
            continue
        seen_shapes.add(shape)
        chosen.append(task)
        if len(chosen) == count:
            return tuple(chosen)
    for task in candidates:  # not enough distinct shapes; fall back to typicality
        if task not in chosen:
            chosen.append(task)
        if len(chosen) == count:
            break
    return tuple(chosen)


def build_pilot_plan(
    pattern: TaskPattern,
    suitability: SuitabilityScore,
    context: PatternContext,
    settings: AnalysisSettings,
    *,
    task_count: int = 3,
) -> PilotPlan:
    repository, repository_rationale = choose_repository(pattern, context)
    candidates: Sequence[TaskObservation] = rank_by_typicality(context.tasks, pattern.metrics)
    if repository is not None:
        in_repo = [task for task in candidates if task.repository == repository.name]
        candidates = in_repo or candidates
    chosen = _diverse(candidates, task_count)

    metrics = pattern.metrics
    risks = list(suitability.risks[:4])
    if metrics.revert_rate > 0.05:
        risks.append(
            f"{metrics.revert_rate:.0%} of historical instances were reverted; require a "
            "rollback plan for the pilot tasks."
        )
    if metrics.ci_coverage < 0.8:
        risks.append(
            f"CI only observed on {metrics.ci_coverage:.0%} of instances, so autonomous "
            "verification is partial."
        )
    if suitability.score < settings.min_suitability_for_pilot:
        risks.append(
            f"Suitability {suitability.score:g} is below the "
            f"{settings.min_suitability_for_pilot:g} pilot threshold; treat this as a "
            "supervised experiment, not a delegation."
        )

    success_criteria = (
        f"At least {max(2, task_count - 1)} of {task_count} tasks reach a mergeable state "
        "with no human code edits",
        "Every merged task passes the verification steps above",
        f"Median human time per task drops below {max(0.5, metrics.median_task_hours * 0.4):.1f}h "
        f"(historical median {metrics.median_task_hours:g}h)",
        "No reverts within two weeks of merge",
    )

    return PilotPlan(
        repository=repository.name if repository else "unknown",
        repository_rationale=repository_rationale,
        task_type=pattern.name,
        tasks=tuple(_pilot_task(task, pattern, suitability) for task in chosen),
        required_tools=_default_tools(pattern.dominant_category),
        expected_difficulty=_difficulty(suitability.score, metrics.median_files_changed),
        verification_method=_verification_steps(repository, pattern),
        success_criteria=success_criteria,
        risks=tuple(dict.fromkeys(risks)),
        setup_gaps=suitability.blockers,
        expected_suitability=suitability.score,
        confidence=suitability.confidence,
    )
