"""End-to-end analysis: conclusions must be derived from the raw activity."""

from __future__ import annotations

import pytest

from devin_pilot.analysis.pipeline import AnalysisPipeline
from devin_pilot.config import Settings
from devin_pilot.errors import InsufficientDataError
from devin_pilot.models.opportunity import Verdict
from devin_pilot.models.report import AnalysisReport
from devin_pilot.models.source import SourceDataset, SourceKind
from devin_pilot.models.task import TaskCategory
from factories import NOW


def test_report_covers_the_dataset(report: AnalysisReport, dataset: SourceDataset) -> None:
    summary = report.summary
    assert summary.organization == dataset.organization
    assert summary.repositories_analyzed == len(dataset.repositories)
    assert summary.pull_requests_analyzed == len(dataset.pull_requests)
    assert summary.tasks_mined == len(report.tasks)
    assert 0 < summary.tasks_mined <= len(dataset.pull_requests)
    assert summary.estimated_annual_hours > 0
    assert 0 < summary.automatable_annual_hours < summary.estimated_annual_hours
    assert 0 <= summary.average_suitability <= 100


def test_opportunities_are_ranked_and_traceable(report: AnalysisReport) -> None:
    assert report.opportunities
    scores = [opportunity.priority_score for opportunity in report.opportunities]
    assert scores == sorted(scores, reverse=True)
    assert [opportunity.rank for opportunity in report.opportunities] == list(
        range(1, len(report.opportunities) + 1)
    )

    task_keys = {task.key for task in report.tasks}
    pattern_ids = {pattern.id for pattern in report.patterns}
    for opportunity in report.opportunities:
        assert opportunity.pattern_id in pattern_ids
        assert report.pattern(opportunity.pattern_id) is not None
        assert opportunity.evidence
        for item in opportunity.evidence:
            assert item.task_key in task_keys
            assert report.task(item.task_key) is not None
        assert opportunity.suitability.components
        assert opportunity.priority_components


def test_pilot_plans_exist_for_recommended_work_only(report: AnalysisReport) -> None:
    for opportunity in report.opportunities:
        if opportunity.verdict is Verdict.PILOT_NOW:
            assert opportunity.pilot is not None
            assert opportunity.pilot.tasks
            assert opportunity.pilot.repository in opportunity.repositories
        if opportunity.verdict is Verdict.HUMAN_LED:
            pytest.fail("human-led work must not be listed as an opportunity")

    # The "first three things to use Devin for" are the top-ranked opportunities, so
    # they must carry runnable plans.
    for opportunity in report.opportunities[:3]:
        assert opportunity.verdict is Verdict.PILOT_NOW
        assert opportunity.pilot is not None and opportunity.pilot.tasks


JUDGEMENT_HEAVY = {
    TaskCategory.ARCHITECTURE,
    TaskCategory.FEATURE,
    TaskCategory.PERFORMANCE,
    TaskCategory.DATABASE_MIGRATION,
    TaskCategory.SECURITY_FIX,
}


def test_judgement_heavy_work_is_reported_as_human_led(report: AnalysisReport) -> None:
    assert report.human_led
    categories = {opportunity.category for opportunity in report.human_led}
    assert categories <= JUDGEMENT_HEAVY
    for opportunity in report.human_led:
        assert opportunity.verdict is Verdict.HUMAN_LED
        assert opportunity.pilot is None
    human_led_ids = {opportunity.id for opportunity in report.human_led}
    assert human_led_ids.isdisjoint({o.id for o in report.opportunities})


def test_repository_summaries_expose_readiness_gaps(report: AnalysisReport) -> None:
    summaries = report.summary.repositories
    assert summaries
    assert any(summary.readiness_gaps for summary in summaries), (
        "the demo organization deliberately contains repositories missing CI or tests"
    )
    for summary in summaries:
        assert 0.0 <= summary.agent_readiness <= 1.0


def test_analysis_is_deterministic(dataset: SourceDataset, settings: Settings) -> None:
    first = AnalysisPipeline(settings).run(dataset)
    second = AnalysisPipeline(settings).run(dataset)

    assert first.id == second.id
    assert first.model_dump(exclude={"created_at"}) == second.model_dump(exclude={"created_at"})


def test_no_llm_enrichment_by_default(report: AnalysisReport) -> None:
    """Scores must come from measurements; an LLM may only ever add prose."""
    assert report.llm_enrichment_used is False


def test_empty_dataset_is_rejected_instead_of_inventing_results(settings: Settings) -> None:
    empty = SourceDataset(
        organization="acme",
        collected_at=NOW,
        source=SourceKind.SYNTHETIC,
    )
    with pytest.raises(InsufficientDataError):
        AnalysisPipeline(settings).run(empty)
