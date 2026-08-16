"""Engineering effort estimation.

Wall-clock time from PR open to merge is *not* effort: it is dominated by waiting
for reviewers. We therefore estimate hands-on-keyboard hours from work volume
signals we can actually observe, and expose the formula so that any number the
product reports can be re-derived and argued with:

    hours = hours_per_100_lines * (churn / 100)
          + hours_per_file       * files_changed
          + hours_per_commit     * commits
          + hours_per_review_cycle * (review_cycles + changes_requested)
          + ci_rework_penalty

The coefficients live in :class:`devin_pilot.config.AnalysisSettings` so a Deployed
Engineer can calibrate them against an organization's own estimates, and every
estimate is capped by ``max_hours_per_task`` so one giant refactor cannot dominate
an annual total.
"""

from __future__ import annotations

from dataclasses import dataclass

from devin_pilot.config import AnalysisSettings


@dataclass(frozen=True)
class EffortInputs:
    """Observed volume signals for one task."""

    churn: int
    files_changed: int
    commit_count: int
    review_cycles: int
    changes_requested: int
    ci_reruns: int
    author_is_bot: bool


@dataclass(frozen=True)
class EffortEstimate:
    hours: float
    breakdown: tuple[tuple[str, float], ...]
    formula: str


_FORMULA = (
    "hours = {c_lines}*(churn/100) + {c_file}*files + {c_commit}*commits "
    "+ {c_review}*(review_cycles + changes_requested) + 0.25*ci_reruns"
)

BOT_AUTHORED_REVIEW_ONLY_HOURS = 0.4
"""Bot-authored PRs cost humans review time only; that is what we count."""


def estimate_task_hours(inputs: EffortInputs, settings: AnalysisSettings) -> EffortEstimate:
    """Estimate human hours for one engineering task."""
    formula = _FORMULA.format(
        c_lines=settings.hours_per_100_lines,
        c_file=settings.hours_per_file,
        c_commit=settings.hours_per_commit,
        c_review=settings.hours_per_review_cycle,
    )

    if inputs.author_is_bot and settings.exclude_bot_authored_from_effort:
        review_hours = BOT_AUTHORED_REVIEW_ONLY_HOURS * max(1, inputs.review_cycles)
        return EffortEstimate(
            hours=round(min(review_hours, settings.max_hours_per_task), 3),
            breakdown=(("human review of automated change", round(review_hours, 3)),),
            formula="bot-authored: hours = 0.4 * review_cycles (human review only)",
        )

    lines_hours = settings.hours_per_100_lines * (inputs.churn / 100.0)
    file_hours = settings.hours_per_file * inputs.files_changed
    commit_hours = settings.hours_per_commit * inputs.commit_count
    review_hours = settings.hours_per_review_cycle * (
        inputs.review_cycles + inputs.changes_requested
    )
    ci_hours = 0.25 * max(0, inputs.ci_reruns)

    total = lines_hours + file_hours + commit_hours + review_hours + ci_hours
    total = min(total, settings.max_hours_per_task)
    breakdown = (
        ("code volume", round(lines_hours, 3)),
        ("file spread", round(file_hours, 3)),
        ("iteration (commits)", round(commit_hours, 3)),
        ("review load", round(review_hours, 3)),
        ("CI rework", round(ci_hours, 3)),
    )
    return EffortEstimate(hours=round(total, 3), breakdown=breakdown, formula=formula)
