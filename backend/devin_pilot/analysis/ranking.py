"""Opportunity ranking.

Suitability answers "would an agent do this well?". Ranking answers the question a
Deployed Engineer actually has: "what should we do *first*?". Those differ -- a
perfectly suitable task that happens twice a year is a worse pilot than a slightly
messier task that happens 200 times a year, because the pilot has to produce visible
leverage quickly.

    priority = 0.35 * suitability
             + 0.25 * impact (annual hours recovered, log-scaled)
             + 0.15 * frequency (log-scaled)
             + 0.10 * confidence
             + 0.08 * ease of deployment (repository readiness)
             + 0.07 * verification quality

Every term is reported as a :class:`ScoreComponent`, so the ordering is inspectable.
"""

from __future__ import annotations

import math

from devin_pilot.analysis.suitability import PatternContext
from devin_pilot.models.opportunity import Confidence, ImpactLevel, ScoreComponent, SuitabilityScore
from devin_pilot.models.task import TaskPattern

PRIORITY_WEIGHTS: dict[str, float] = {
    "suitability": 35.0,
    "impact": 25.0,
    "frequency": 15.0,
    "confidence": 10.0,
    "ease_of_deployment": 8.0,
    "verification_quality": 7.0,
}

_CONFIDENCE_VALUE: dict[Confidence, float] = {
    Confidence.HIGH: 1.0,
    Confidence.MEDIUM: 0.6,
    Confidence.LOW: 0.25,
}


def _log_scale(value: float, ceiling: float) -> float:
    """Log-scale a positive quantity into 0..1 with diminishing returns."""
    if value <= 0:
        return 0.0
    return min(1.0, math.log1p(value) / math.log1p(ceiling))


def automatable_annual_hours(
    pattern: TaskPattern, suitability: SuitabilityScore, cap: float
) -> float:
    """Hours per year an agent could plausibly absorb from this pattern.

    Scaled by suitability (an agent will not absorb work it is bad at) and capped,
    because even fully automated work keeps human review overhead. This is an
    estimate of *capacity shifted*, not a savings promise.
    """
    share = min(cap, (suitability.score / 100.0) * cap)
    return round(pattern.metrics.estimated_annual_hours * share, 1)


def impact_level(annual_hours: float, tasks_per_year: float) -> ImpactLevel:
    if annual_hours >= 250 and tasks_per_year >= 12:
        return ImpactLevel.HIGH
    if annual_hours >= 80 or tasks_per_year >= 25:
        return ImpactLevel.MEDIUM
    return ImpactLevel.LOW


def priority_components(
    pattern: TaskPattern,
    suitability: SuitabilityScore,
    context: PatternContext,
    automatable_hours: float,
) -> tuple[ScoreComponent, ...]:
    metrics = pattern.metrics
    verification = next(
        (c.value for c in suitability.components if c.key == "verification"), 0.0
    )
    values: dict[str, tuple[float, str, tuple[str, ...]]] = {
        "suitability": (
            suitability.score / 100.0,
            f"Suitability score of {suitability.score:g}/100",
            (f"suitability {suitability.score:g}/100",),
        ),
        "impact": (
            _log_scale(automatable_hours, 2000.0),
            f"~{automatable_hours:,.0f} engineering hours per year could shift to an agent",
            (
                f"{metrics.estimated_annual_hours:,.0f}h/yr observed for this pattern",
                f"{automatable_hours:,.0f}h/yr agent-addressable at this suitability",
            ),
        ),
        "frequency": (
            _log_scale(metrics.tasks_per_year, 250.0),
            f"Happens about {metrics.tasks_per_year:g} times per year",
            (f"{metrics.task_count} tasks in a {metrics.observation_window_days:.0f}-day window",),
        ),
        "confidence": (
            _CONFIDENCE_VALUE[suitability.confidence],
            f"{suitability.confidence.value.title()} confidence in the evidence",
            suitability.confidence_reasons[:3],
        ),
        "ease_of_deployment": (
            context.best_readiness,
            f"The best candidate repository is {context.best_readiness:.0%} agent-ready "
            f"(mean across affected repositories: {context.readiness:.0%})",
            (
                f"best repository readiness {context.best_readiness:.2f}",
                f"mean repository readiness {context.readiness:.2f}",
            ),
        ),
        "verification_quality": (
            verification,
            f"Verification signal strength {verification:.0%}",
            (
                f"CI coverage {metrics.ci_coverage:.0%}",
                f"CI pass rate {metrics.ci_pass_rate:.0%}",
            ),
        ),
    }

    components: list[ScoreComponent] = []
    for key, weight in PRIORITY_WEIGHTS.items():
        value, explanation, evidence = values[key]
        clamped = max(0.0, min(1.0, value))
        components.append(
            ScoreComponent(
                key=key,
                label=key.replace("_", " ").title(),
                direction=1,
                weight=weight,
                value=round(clamped, 4),
                contribution=round(weight * clamped, 2),
                explanation=explanation,
                evidence=tuple(evidence),
            )
        )
    return tuple(components)


def priority_score(components: tuple[ScoreComponent, ...]) -> float:
    return round(min(100.0, sum(component.contribution for component in components)), 1)
