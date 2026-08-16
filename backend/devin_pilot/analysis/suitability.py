"""The agent-suitability model.

The score is a weighted sum of normalized, *measured* signals. It is deliberately not
an LLM judgement: every component states its weight, the measurement it used and the
raw evidence behind that measurement, so a Deployed Engineer can disagree with a
number rather than with a vibe.

    suitability = repetition + predictability + verification + historical_success
                + bounded_scope + context_availability + environment_readiness
                + low_collaboration_overhead
                - ambiguity - cross_team_dependencies - architectural_judgment

Positive weights sum to 100; penalties can remove up to 36 points. The result is
clamped to 0..100.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from devin_pilot.config import AnalysisSettings
from devin_pilot.models.opportunity import Confidence, ScoreComponent, SuitabilityScore
from devin_pilot.models.source import Repository
from devin_pilot.models.task import (
    HUMAN_LED_CATEGORIES,
    TaskCategory,
    TaskObservation,
    TaskPattern,
)

POSITIVE_WEIGHTS: dict[str, float] = {
    "repetition": 18.0,
    "verification": 18.0,
    "predictability": 14.0,
    "historical_success": 14.0,
    "bounded_scope": 10.0,
    "low_collaboration_overhead": 10.0,
    "context_availability": 8.0,
    "environment_readiness": 8.0,
}
PENALTY_WEIGHTS: dict[str, float] = {
    "ambiguity": 12.0,
    "cross_team_dependencies": 10.0,
    "architectural_judgment": 14.0,
}

_JUDGEMENT_HEAVY: dict[TaskCategory, float] = {
    TaskCategory.ARCHITECTURE: 1.0,
    TaskCategory.FEATURE: 0.75,
    TaskCategory.PERFORMANCE: 0.6,
    TaskCategory.DATABASE_MIGRATION: 0.55,
    TaskCategory.REFACTORING: 0.45,
    TaskCategory.INFRASTRUCTURE: 0.4,
    TaskCategory.SECURITY_FIX: 0.4,
    TaskCategory.BUG_FIX: 0.3,
    TaskCategory.API_MIGRATION: 0.2,
    TaskCategory.OBSERVABILITY: 0.2,
    TaskCategory.CI_FIX: 0.2,
    TaskCategory.CONFIGURATION: 0.15,
    TaskCategory.TEST_COVERAGE: 0.1,
    TaskCategory.DOCUMENTATION: 0.05,
    TaskCategory.LINT_TYPE_FIX: 0.0,
    TaskCategory.DEPENDENCY_UPGRADE: 0.0,
    TaskCategory.RELEASE: 0.1,
    TaskCategory.FRAMEWORK_MIGRATION: 0.35,
    TaskCategory.UNCLASSIFIED: 0.4,
}


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _scale_down(value: float, good: float, bad: float) -> float:
    """1.0 when ``value <= good``, 0.0 when ``value >= bad``, linear in between."""
    if bad <= good:
        return 1.0 if value <= good else 0.0
    return _clamp((bad - value) / (bad - good))


def _scale_up(value: float, low: float, high: float) -> float:
    if high <= low:
        return 1.0 if value >= high else 0.0
    return _clamp((value - low) / (high - low))


@dataclass(frozen=True)
class PatternContext:
    """Everything the scorer needs beyond the pattern itself."""

    tasks: tuple[TaskObservation, ...]
    repositories: tuple[Repository, ...]

    @property
    def readiness(self) -> float:
        """Mean agent-readiness of the repositories this pattern occurs in."""
        if not self.repositories:
            return 0.0
        return sum(repo.infrastructure.readiness for repo in self.repositories) / len(
            self.repositories
        )

    @property
    def best_readiness(self) -> float:
        """Readiness of the best candidate repository: where a pilot would actually run."""
        if not self.repositories:
            return 0.0
        return max(repo.infrastructure.readiness for repo in self.repositories)

    @property
    def repositories_without_ci(self) -> tuple[str, ...]:
        return tuple(repo.name for repo in self.repositories if not repo.infrastructure.has_ci)

    @property
    def repositories_without_tests(self) -> tuple[str, ...]:
        return tuple(repo.name for repo in self.repositories if not repo.infrastructure.has_tests)


class SuitabilityScorer:
    """Computes an explainable 0-100 suitability score for a task pattern."""

    def __init__(self, settings: AnalysisSettings) -> None:
        self._settings = settings

    def score(self, pattern: TaskPattern, context: PatternContext) -> SuitabilityScore:
        components: list[ScoreComponent] = [
            self._repetition(pattern),
            self._verification(pattern, context),
            self._predictability(pattern),
            self._historical_success(pattern),
            self._bounded_scope(pattern),
            self._low_collaboration_overhead(pattern),
            self._context_availability(pattern, context),
            self._environment_readiness(context),
            self._ambiguity(pattern, context),
            self._cross_team_dependencies(pattern, context),
            self._architectural_judgment(pattern),
        ]

        positives = sum(c.contribution for c in components if c.direction > 0)
        penalties = -sum(c.contribution for c in components if c.direction < 0)
        raw = positives - penalties
        score = round(_clamp(raw, 0.0, 100.0), 1)

        strengths = tuple(
            c.explanation for c in components if c.direction > 0 and c.value >= 0.7
        )
        risks = tuple(c.explanation for c in components if c.direction < 0 and c.value >= 0.3)
        risks += tuple(
            f"Weak signal: {c.explanation}"
            for c in components
            if c.direction > 0 and c.value <= 0.3
        )
        confidence, reasons = self._confidence(pattern, context)
        return SuitabilityScore(
            score=score,
            positives_total=round(positives, 2),
            penalties_total=round(penalties, 2),
            max_positive_points=sum(POSITIVE_WEIGHTS.values()),
            components=tuple(components),
            strengths=strengths,
            risks=risks,
            blockers=self._blockers(context),
            confidence=confidence,
            confidence_reasons=reasons,
        )

    # ------------------------------------------------------------------ positives
    def _repetition(self, pattern: TaskPattern) -> ScoreComponent:
        metrics = pattern.metrics
        volume = _scale_up(metrics.tasks_per_year, 4.0, 60.0)
        similarity = _scale_up(metrics.title_similarity, 0.15, 0.6)
        overlap = _scale_up(metrics.file_overlap, 0.05, 0.5)
        value = _clamp(0.45 * volume + 0.35 * similarity + 0.2 * overlap)
        return self._component(
            "repetition",
            "Repetition",
            1,
            value,
            f"Occurs about {metrics.tasks_per_year:g} times per year with "
            f"{metrics.title_similarity:.0%} text similarity between instances",
            (
                f"{metrics.task_count} historical tasks in the window",
                f"{metrics.tasks_per_year:g} tasks/year",
                f"mean pairwise text similarity {metrics.title_similarity:.2f}",
                f"mean touched-directory overlap {metrics.file_overlap:.2f}",
            ),
        )

    def _verification(self, pattern: TaskPattern, context: PatternContext) -> ScoreComponent:
        """Can an agent tell, without a human, whether it succeeded?"""
        metrics = pattern.metrics
        ci_coverage = metrics.ci_coverage
        pass_rate = _scale_up(metrics.ci_pass_rate, 0.5, 0.95) if ci_coverage > 0 else 0.0
        tests = _scale_up(metrics.test_touch_rate, 0.05, 0.6)
        repo_tests = 1.0 if not context.repositories_without_tests else 0.4
        value = _clamp(0.45 * ci_coverage + 0.3 * pass_rate + 0.15 * tests + 0.1 * repo_tests)
        evidence = [
            f"{metrics.ci_coverage:.0%} of these tasks ran CI",
            f"{metrics.ci_pass_rate:.0%} CI pass rate",
            f"{metrics.test_touch_rate:.0%} of tasks touch test files",
        ]
        if metrics.ci_first_attempt_pass_rate is not None:
            evidence.append(
                f"{metrics.ci_first_attempt_pass_rate:.0%} passed CI on the first attempt"
            )
        if context.repositories_without_ci:
            evidence.append(
                "no CI in: " + ", ".join(context.repositories_without_ci[:4])
            )
        return self._component(
            "verification",
            "Automated verification",
            1,
            value,
            f"{metrics.ci_coverage:.0%} of instances have CI attached with a "
            f"{metrics.ci_pass_rate:.0%} pass rate, so success is machine-checkable",
            tuple(evidence),
        )

    def _predictability(self, pattern: TaskPattern) -> ScoreComponent:
        metrics = pattern.metrics
        dispersion = _scale_down(metrics.size_dispersion, 0.6, 2.2)
        tail = _scale_down(
            metrics.p90_files_changed / max(1.0, metrics.median_files_changed), 2.0, 7.0
        )
        review_stability = _scale_down(metrics.median_review_cycles, 1.0, 4.0)
        value = _clamp(0.45 * dispersion + 0.3 * tail + 0.25 * review_stability)
        return self._component(
            "predictability",
            "Predictability",
            1,
            value,
            f"Task size is consistent (churn CV {metrics.size_dispersion:.2f}, "
            f"p90/median files {metrics.p90_files_changed:g}/{metrics.median_files_changed:g})",
            (
                f"churn coefficient of variation {metrics.size_dispersion:.2f}",
                f"median {metrics.median_files_changed:g} files, p90 "
                f"{metrics.p90_files_changed:g} files",
                f"median {metrics.median_review_cycles:g} review cycles",
            ),
        )

    def _historical_success(self, pattern: TaskPattern) -> ScoreComponent:
        metrics = pattern.metrics
        merge = _scale_up(metrics.merge_rate, 0.6, 0.97)
        revert = _scale_down(metrics.revert_rate, 0.01, 0.12)
        changes = _scale_down(metrics.changes_requested_rate, 0.1, 0.6)
        value = _clamp(0.45 * merge + 0.3 * revert + 0.25 * changes)
        return self._component(
            "historical_success",
            "Historical success",
            1,
            value,
            f"{metrics.merge_rate:.0%} of these tasks merged, {metrics.revert_rate:.0%} "
            f"were reverted, {metrics.changes_requested_rate:.0%} needed changes requested",
            (
                f"merge rate {metrics.merge_rate:.0%}",
                f"revert rate {metrics.revert_rate:.0%}",
                f"changes-requested rate {metrics.changes_requested_rate:.0%}",
            ),
        )

    def _bounded_scope(self, pattern: TaskPattern) -> ScoreComponent:
        metrics = pattern.metrics
        files = _scale_down(metrics.median_files_changed, 5.0, 25.0)
        churn = _scale_down(metrics.median_churn, 150.0, 1200.0)
        commits = _scale_down(metrics.median_commits, 2.0, 10.0)
        value = _clamp(0.4 * files + 0.35 * churn + 0.25 * commits)
        return self._component(
            "bounded_scope",
            "Bounded scope",
            1,
            value,
            f"Median task changes {metrics.median_files_changed:g} files / "
            f"{metrics.median_churn:g} lines across {metrics.median_commits:g} commits",
            (
                f"median {metrics.median_files_changed:g} files changed",
                f"median churn {metrics.median_churn:g} lines",
                f"median {metrics.median_commits:g} commits",
            ),
        )

    def _low_collaboration_overhead(self, pattern: TaskPattern) -> ScoreComponent:
        metrics = pattern.metrics
        cycles = _scale_down(metrics.median_review_cycles, 1.0, 4.0)
        review_wait = (
            _scale_down(metrics.median_hours_to_first_review, 8.0, 72.0)
            if metrics.median_hours_to_first_review is not None
            else 0.5
        )
        merge_speed = (
            _scale_down(metrics.median_hours_to_merge, 24.0, 336.0)
            if metrics.median_hours_to_merge is not None
            else 0.5
        )
        value = _clamp(0.4 * cycles + 0.25 * review_wait + 0.35 * merge_speed)
        merge_hours = metrics.median_hours_to_merge
        return self._component(
            "low_collaboration_overhead",
            "Low coordination overhead",
            1,
            value,
            (
                f"Median {metrics.median_review_cycles:g} review cycles and "
                f"{merge_hours:g}h to merge"
                if merge_hours is not None
                else f"Median {metrics.median_review_cycles:g} review cycles"
            ),
            (
                f"median {metrics.median_review_cycles:g} review cycles",
                f"median time to first review: {metrics.median_hours_to_first_review}h",
                f"median time to merge: {metrics.median_hours_to_merge}h",
            ),
        )

    def _context_availability(
        self, pattern: TaskPattern, context: PatternContext
    ) -> ScoreComponent:
        """Would an agent have enough written context to start unaided?"""
        metrics = pattern.metrics
        linked = _scale_up(metrics.linked_issue_rate, 0.1, 0.7)
        descriptions = [
            task.features.description_length for task in context.tasks
        ]
        mean_description = sum(descriptions) / len(descriptions) if descriptions else 0.0
        described = _scale_up(mean_description, 60.0, 500.0)
        docs = sum(
            1 for repo in context.repositories if repo.infrastructure.has_setup_docs
        ) / max(1, len(context.repositories))
        value = _clamp(0.4 * linked + 0.35 * described + 0.25 * docs)
        return self._component(
            "context_availability",
            "Context availability",
            1,
            value,
            f"{metrics.linked_issue_rate:.0%} of tasks link an issue and descriptions "
            f"average {mean_description:.0f} characters",
            (
                f"linked-issue rate {metrics.linked_issue_rate:.0%}",
                f"mean PR description length {mean_description:.0f} chars",
                f"{docs:.0%} of affected repositories have setup docs",
            ),
        )

    def _environment_readiness(self, context: PatternContext) -> ScoreComponent:
        readiness = context.readiness
        missing: list[str] = []
        if context.repositories_without_ci:
            missing.append("CI: " + ", ".join(context.repositories_without_ci[:3]))
        if context.repositories_without_tests:
            missing.append("tests: " + ", ".join(context.repositories_without_tests[:3]))
        return self._component(
            "environment_readiness",
            "Environment readiness",
            1,
            _clamp(readiness),
            f"Affected repositories are {readiness:.0%} agent-ready "
            "(setup docs, tests, CI, lint, types, containerization)",
            tuple(missing) or ("all affected repositories have the expected tooling",),
        )

    # ------------------------------------------------------------------ penalties
    def _ambiguity(self, pattern: TaskPattern, context: PatternContext) -> ScoreComponent:
        metrics = pattern.metrics
        confidences = [task.category_confidence for task in context.tasks]
        mean_confidence = sum(confidences) / len(confidences) if confidences else 0.0
        classification_doubt = 1.0 - _clamp(mean_confidence)
        text_spread = 1.0 - _scale_up(metrics.title_similarity, 0.1, 0.55)
        discussion = _scale_up(
            sum(task.features.human_comment_count for task in context.tasks)
            / max(1, len(context.tasks)),
            3.0,
            20.0,
        )
        incubation = (
            _scale_up(
                _mean_optional([task.features.hours_issue_to_pr for task in context.tasks]) or 0.0,
                72.0,
                800.0,
            )
            if context.tasks
            else 0.0
        )
        value = _clamp(
            0.3 * classification_doubt + 0.3 * text_spread + 0.25 * discussion + 0.15 * incubation
        )
        mean_comments = sum(t.features.human_comment_count for t in context.tasks) / max(
            1, len(context.tasks)
        )
        return self._component(
            "ambiguity",
            "Ambiguity",
            -1,
            value,
            f"Instances vary in shape ({metrics.title_similarity:.0%} similarity) and "
            f"attract {mean_comments:.1f} human comments on average",
            (
                f"mean classification confidence {mean_confidence:.2f}",
                f"mean pairwise similarity {metrics.title_similarity:.2f}",
                f"mean human comments per task {mean_comments:.1f}",
            ),
        )

    def _cross_team_dependencies(
        self, pattern: TaskPattern, context: PatternContext
    ) -> ScoreComponent:
        metrics = pattern.metrics
        repo_spread = _scale_up(float(len(metrics.repositories)), 2.0, 6.0)
        reviewers = _scale_up(
            sum(task.features.reviewer_count for task in context.tasks)
            / max(1, len(context.tasks)),
            1.5,
            4.0,
        )
        directories = _scale_up(
            sum(task.features.directories_touched for task in context.tasks)
            / max(1, len(context.tasks)),
            4.0,
            15.0,
        )
        value = _clamp(0.35 * repo_spread + 0.35 * reviewers + 0.3 * directories)
        task_count = max(1, len(context.tasks))
        mean_reviewers = sum(t.features.reviewer_count for t in context.tasks) / task_count
        mean_directories = sum(t.features.directories_touched for t in context.tasks) / task_count
        return self._component(
            "cross_team_dependencies",
            "Cross-team dependency surface",
            -1,
            value,
            f"Work spans {len(metrics.repositories)} repositories and pulls in "
            f"{mean_reviewers:.1f} reviewers per task on average",
            (
                f"{len(metrics.repositories)} repositories affected",
                f"mean reviewers per task {mean_reviewers:.1f}",
                f"mean directories touched per task {mean_directories:.1f}",
            ),
        )

    def _architectural_judgment(self, pattern: TaskPattern) -> ScoreComponent:
        metrics = pattern.metrics
        category_prior = _JUDGEMENT_HEAVY.get(pattern.dominant_category, 0.4)
        size = _scale_up(metrics.median_files_changed, 8.0, 30.0)
        iteration = _scale_up(metrics.median_review_cycles, 2.0, 6.0)
        value = _clamp(0.5 * category_prior + 0.25 * size + 0.25 * iteration)
        return self._component(
            "architectural_judgment",
            "Architectural judgement required",
            -1,
            value,
            f"'{pattern.dominant_category.value.replace('_', ' ')}' work of this size "
            f"(median {metrics.median_files_changed:g} files, "
            f"{metrics.median_review_cycles:g} review cycles) needs design decisions",
            (
                f"category judgement prior {category_prior:.2f}",
                f"median {metrics.median_files_changed:g} files changed",
                f"median {metrics.median_review_cycles:g} review cycles",
            ),
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _component(
        key: str,
        label: str,
        direction: int,
        value: float,
        explanation: str,
        evidence: Sequence[str],
    ) -> ScoreComponent:
        weight = POSITIVE_WEIGHTS[key] if direction > 0 else PENALTY_WEIGHTS[key]
        return ScoreComponent(
            key=key,
            label=label,
            direction=direction,
            weight=weight,
            value=round(_clamp(value), 4),
            contribution=round(direction * weight * _clamp(value), 2),
            explanation=explanation,
            evidence=tuple(evidence),
        )

    def _confidence(
        self, pattern: TaskPattern, context: PatternContext
    ) -> tuple[Confidence, tuple[str, ...]]:
        metrics = pattern.metrics
        reasons: list[str] = []
        points = 0

        if metrics.task_count >= self._settings.high_confidence_min_tasks:
            points += 2
            reasons.append(f"{metrics.task_count} historical examples")
        elif metrics.task_count >= self._settings.min_tasks_per_pattern:
            points += 1
            reasons.append(f"only {metrics.task_count} historical examples")
        else:
            reasons.append(f"very thin evidence ({metrics.task_count} examples)")

        if metrics.ci_coverage >= 0.8:
            points += 1
            reasons.append("CI signal available on most instances")
        else:
            reasons.append(f"CI signal on only {metrics.ci_coverage:.0%} of instances")

        if metrics.observation_window_days >= 180:
            points += 1
            reasons.append(
                f"{metrics.observation_window_days:.0f}-day observation window"
            )
        else:
            reasons.append(
                f"short observation window ({metrics.observation_window_days:.0f} days)"
            )

        if pattern.category_purity >= 0.8:
            points += 1
            reasons.append(f"{pattern.category_purity:.0%} category purity in the cluster")
        else:
            reasons.append(f"mixed cluster ({pattern.category_purity:.0%} purity)")

        if context.readiness < 0.5:
            points -= 1
            reasons.append("affected repositories lack agent tooling, so estimates are soft")

        if points >= 4:
            return Confidence.HIGH, tuple(reasons)
        if points >= 2:
            return Confidence.MEDIUM, tuple(reasons)
        return Confidence.LOW, tuple(reasons)

    @staticmethod
    def _blockers(context: PatternContext) -> tuple[str, ...]:
        """Gaps that must be closed before *any* pilot of this work can run.

        A repository missing CI is only a blocker when there is nowhere else to run the
        pilot; otherwise it is a constraint on repository choice, reported as a risk.
        """
        if not context.repositories:
            return ()
        verifiable = [
            repo
            for repo in context.repositories
            if repo.infrastructure.has_ci and repo.infrastructure.has_tests
        ]
        if verifiable:
            return ()
        blockers = [
            "No repository affected by this pattern has both CI and a test suite, so an "
            "agent cannot verify its own work: "
            + ", ".join(
                f"{repo.name} ("
                + ", ".join(
                    gap
                    for gap, present in (
                        ("no CI", repo.infrastructure.has_ci),
                        ("no tests", repo.infrastructure.has_tests),
                    )
                    if not present
                )
                + ")"
                for repo in context.repositories[:5]
            )
        ]
        return tuple(blockers)


def is_human_led(pattern: TaskPattern, score: SuitabilityScore, settings: AnalysisSettings) -> bool:
    """Whether this pattern should be reported as human-led rather than piloted."""
    if score.score <= settings.human_led_suitability_ceiling:
        return True
    return (
        pattern.dominant_category in HUMAN_LED_CATEGORIES
        and score.score < settings.min_suitability_for_pilot
    )


def _mean_optional(values: Sequence[float | None]) -> float | None:
    present = [value for value in values if value is not None]
    if not present:
        return None
    return sum(present) / len(present)
