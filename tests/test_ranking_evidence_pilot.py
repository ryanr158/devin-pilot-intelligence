"""Ranking, evidence selection and pilot plan generation."""

from __future__ import annotations

from typing import NamedTuple

from devin_pilot.analysis.evidence import build_evidence, rank_by_typicality
from devin_pilot.analysis.features import FeatureExtractor
from devin_pilot.analysis.pilot import build_pilot_plan, choose_repository
from devin_pilot.analysis.ranking import (
    automatable_annual_hours,
    impact_level,
    priority_components,
    priority_score,
)
from devin_pilot.analysis.suitability import PatternContext, SuitabilityScorer
from devin_pilot.models.opportunity import ImpactLevel, SuitabilityScore
from devin_pilot.models.source import PullRequest, Repository
from devin_pilot.models.task import TaskPattern
from factories import make_pull_request, make_repository
from test_clustering_and_metrics import dependency_pulls
from test_suitability import SETTINGS, pattern_of


class Scored(NamedTuple):
    pattern: TaskPattern
    score: SuitabilityScore
    context: PatternContext


def scored(
    pulls: tuple[PullRequest, ...],
    repositories: tuple[Repository, ...] = (),
) -> Scored:
    tasks = FeatureExtractor(SETTINGS).extract_many(pulls)
    pattern = pattern_of(pulls)
    context = PatternContext(tasks=tasks, repositories=repositories or (make_repository(),))
    return Scored(pattern, SuitabilityScorer(SETTINGS).score(pattern, context), context)


def test_automatable_hours_are_capped_and_scaled_by_suitability() -> None:
    pattern, score, _ = scored(dependency_pulls(24))
    hours = automatable_annual_hours(pattern, score, SETTINGS.agent_automatable_share_cap)

    ceiling = pattern.metrics.estimated_annual_hours * SETTINGS.agent_automatable_share_cap
    assert 0 < hours <= round(ceiling, 1)


def test_impact_level_thresholds() -> None:
    assert impact_level(400.0, 40.0) is ImpactLevel.HIGH
    assert impact_level(120.0, 5.0) is ImpactLevel.MEDIUM
    assert impact_level(10.0, 30.0) is ImpactLevel.MEDIUM
    assert impact_level(5.0, 2.0) is ImpactLevel.LOW


def test_priority_is_a_weighted_sum_of_explained_components() -> None:
    pattern, score, context = scored(dependency_pulls(24))
    hours = automatable_annual_hours(pattern, score, SETTINGS.agent_automatable_share_cap)
    components = priority_components(pattern, score, context, hours)

    assert {c.key for c in components} == {
        "suitability",
        "impact",
        "frequency",
        "confidence",
        "ease_of_deployment",
        "verification_quality",
    }
    assert priority_score(components) == round(
        min(100.0, sum(c.contribution for c in components)), 1
    )
    for component in components:
        assert component.explanation
        assert component.evidence


def test_priority_separates_suitability_from_volume() -> None:
    """Two patterns can be equally suitable; the frequent one must rank higher."""
    rare_pattern, rare_score, rare_context = scored(dependency_pulls(6))
    common_pattern, common_score, common_context = scored(dependency_pulls(60))

    rare = priority_score(
        priority_components(
            rare_pattern,
            rare_score,
            rare_context,
            automatable_annual_hours(rare_pattern, rare_score, 0.85),
        )
    )
    common = priority_score(
        priority_components(
            common_pattern,
            common_score,
            common_context,
            automatable_annual_hours(common_pattern, common_score, 0.85),
        )
    )
    assert common > rare


def test_evidence_mixes_representative_and_recent_tasks_with_real_links() -> None:
    pulls = dependency_pulls(24)
    pattern, _, context = scored(pulls)
    evidence = build_evidence(context.tasks, pattern.metrics, limit=8, representative_count=3)

    assert 3 <= len(evidence) <= 8
    assert sum(1 for item in evidence if item.representative) == 3
    assert all(item.url and item.url.startswith("https://github.com/") for item in evidence)
    assert {item.task_key for item in evidence} <= set(pattern.task_keys) | {
        task.key for task in context.tasks
    }


def test_typicality_ranking_puts_median_sized_tasks_first() -> None:
    pulls = dependency_pulls(20) + (
        make_pull_request(
            999,
            title="chore(deps): bump lodash to the latest patch release",
            files=tuple(f"services/api/vendor/file_{index}.js" for index in range(40)),
            additions=5000,
            deletions=4000,
            commits=25,
        ),
    )
    pattern, _, context = scored(pulls)
    ordered = rank_by_typicality(context.tasks, pattern.metrics)

    assert ordered[0].number != 999
    assert ordered[-1].number == 999


def test_pilot_plan_is_concrete_and_modelled_on_real_history() -> None:
    pattern, score, context = scored(dependency_pulls(24))
    plan = build_pilot_plan(pattern, score, context, SETTINGS)

    assert plan.repository == "repo-a"
    assert plan.task_type == pattern.name
    assert len(plan.tasks) == 3
    historical = {task.key for task in context.tasks}
    for task in plan.tasks:
        assert task.modelled_on in historical
        assert task.rationale
        assert task.verification
        assert task.expected_hours > 0
    assert plan.verification_method
    assert plan.success_criteria
    assert plan.required_tools


def test_pilot_picks_the_most_agent_ready_repository() -> None:
    pulls = tuple(
        pull.model_copy(update={"repository": "weak-repo" if index % 2 else "ready-repo"})
        for index, pull in enumerate(dependency_pulls(24))
    )
    repositories = (
        make_repository("weak-repo", has_ci=False, has_tests=False, has_setup_docs=False),
        make_repository("ready-repo"),
    )
    pattern, score, context = scored(pulls, repositories)

    chosen, rationale = choose_repository(pattern, context)
    assert chosen is not None and chosen.name == "ready-repo"
    assert rationale
    assert build_pilot_plan(pattern, score, context, SETTINGS).repository == "ready-repo"


def test_pilot_plan_flags_setup_gaps_when_infrastructure_is_missing() -> None:
    pattern, score, context = scored(
        dependency_pulls(24),
        (make_repository(has_ci=False, has_tests=False),),
    )
    plan = build_pilot_plan(pattern, score, context, SETTINGS)

    assert plan.setup_gaps
    assert plan.risks
