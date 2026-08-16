"""Rule-based classification of pull requests into seed categories."""

from __future__ import annotations

import pytest

from devin_pilot.analysis.classification import RuleClassifier
from devin_pilot.models.task import TaskCategory
from factories import make_pull_request


@pytest.mark.parametrize(
    ("title", "body", "files", "labels", "expected"),
    [
        (
            "chore(deps): bump lodash from 4.17.20 to 4.17.21",
            "Automated update.",
            ("package.json",),
            ("dependencies",),
            TaskCategory.DEPENDENCY_UPGRADE,
        ),
        (
            "Fix off-by-one error in pagination cursor",
            "Users saw duplicated rows on page 2.",
            ("src/pagination.ts",),
            ("bug",),
            TaskCategory.BUG_FIX,
        ),
        (
            "Add missing unit tests for the refund service",
            "Coverage for refund edge cases.",
            ("test/refund.spec.ts",),
            (),
            TaskCategory.TEST_COVERAGE,
        ),
        (
            "Update setup instructions in the README",
            "Docs were outdated.",
            ("README.md",),
            ("documentation",),
            TaskCategory.DOCUMENTATION,
        ),
        (
            "Fix flaky CI job on the release workflow",
            "The workflow timed out intermittently.",
            (".github/workflows/release.yml",),
            (),
            TaskCategory.CI_FIX,
        ),
        (
            "Resolve mypy and eslint violations in billing",
            "Type errors after the strict-mode rollout.",
            ("src/billing.ts",),
            (),
            TaskCategory.LINT_TYPE_FIX,
        ),
        (
            "Redesign the event bus to decouple services",
            "Architectural change: introduces a new boundary between services.",
            ("src/events/bus.ts",),
            ("architecture",),
            TaskCategory.ARCHITECTURE,
        ),
    ],
)
def test_rules_classify_recognisable_work(
    title: str,
    body: str,
    files: tuple[str, ...],
    labels: tuple[str, ...],
    expected: TaskCategory,
) -> None:
    pull = make_pull_request(1, title=title, body=body, files=files, labels=labels)
    result = RuleClassifier().classify(pull)

    assert result.category is expected
    assert result.confidence > 0
    assert result.signals, "a category must always be traceable to the signals that produced it"


def test_unrecognized_work_is_left_unclassified_rather_than_guessed() -> None:
    pull = make_pull_request(
        2,
        title="Tuesday",
        body="",
        files=("src/thing.ts",),
        labels=(),
    )
    result = RuleClassifier().classify(pull)

    assert result.category is TaskCategory.UNCLASSIFIED
    assert result.confidence == 0.0


def test_classification_is_stable_for_the_same_input() -> None:
    pull = make_pull_request(3)
    classifier = RuleClassifier()
    assert classifier.classify(pull) == classifier.classify(pull)
