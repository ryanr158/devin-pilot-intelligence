"""Task classification.

The classifier is intentionally boring and auditable: a weighted rule set over
*observable* signals (labels, normalized titles, changed paths). Every decision
records the signals that produced it, so a Deployed Engineer can see exactly why a
pull request was called a dependency upgrade.

The seed taxonomy is a starting point, not the answer. Anything the rules cannot
resolve stays ``UNCLASSIFIED`` and is handed to (a) the optional LLM classifier and
(b) clustering, which can still discover a pattern the taxonomy has no name for.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from devin_pilot.models.source import PullRequest
from devin_pilot.models.task import ClassificationMethod, TaskCategory


@dataclass(frozen=True)
class Classification:
    category: TaskCategory
    confidence: float
    signals: tuple[str, ...]
    method: ClassificationMethod = ClassificationMethod.RULES


@dataclass(frozen=True)
class Rule:
    """One piece of evidence pointing at a category."""

    category: TaskCategory
    weight: float
    label: str
    title_pattern: re.Pattern[str] | None = None
    body_pattern: re.Pattern[str] | None = None
    labels: tuple[str, ...] = ()
    path_pattern: re.Pattern[str] | None = None
    path_only: bool = False
    """When True, the rule requires *every* changed path to match."""


def _p(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


RULES: tuple[Rule, ...] = (
    # --- dependency upgrades ------------------------------------------------
    Rule(
        TaskCategory.DEPENDENCY_UPGRADE,
        3.0,
        "title matches a dependency bump",
        title_pattern=_p(r"\b(bump|upgrade|update|bumps)\b.*\b(from|to|->|→)\b"),
    ),
    Rule(
        TaskCategory.DEPENDENCY_UPGRADE,
        2.5,
        "labelled as a dependency change",
        labels=("dependencies", "deps", "dependency", "renovate", "dependabot"),
    ),
    Rule(
        TaskCategory.DEPENDENCY_UPGRADE,
        2.0,
        "only dependency manifests/lockfiles changed",
        path_pattern=_p(
            r"(package(-lock)?\.json|yarn\.lock|pnpm-lock\.yaml|requirements[\w-]*\.txt|"
            r"poetry\.lock|Pipfile(\.lock)?|go\.(mod|sum)|Gemfile(\.lock)?|Cargo\.(toml|lock)|"
            r"pom\.xml|build\.gradle|composer\.(json|lock))$"
        ),
        path_only=True,
    ),
    # --- tests --------------------------------------------------------------
    Rule(
        TaskCategory.TEST_COVERAGE,
        3.0,
        "title is about adding or extending tests",
        title_pattern=_p(r"\b(add|increase|improve|extend|more|missing)\b.*\b(tests?|coverage|specs?)\b"),
    ),
    Rule(
        TaskCategory.TEST_COVERAGE,
        2.5,
        "only test files changed",
        path_pattern=_p(r"(^|/)(tests?|__tests__|spec)/|(_test|_spec|\.test|\.spec)\.[\w]+$"),
        path_only=True,
    ),
    Rule(
        TaskCategory.TEST_COVERAGE,
        1.5,
        "labelled as tests",
        labels=("tests", "test", "testing", "coverage"),
    ),
    # --- CI -----------------------------------------------------------------
    Rule(
        TaskCategory.CI_FIX,
        3.0,
        "title is about broken or flaky CI",
        title_pattern=_p(r"\b(ci|pipeline|build|workflow)\b.*\b(fix|red|broken|unbreak|fail\w*)\b|\bflaky\b"),
    ),
    Rule(
        TaskCategory.CI_FIX,
        2.0,
        "labelled as CI/flaky",
        labels=("ci", "ci/cd", "flaky-test", "build"),
    ),
    Rule(
        TaskCategory.CI_FIX,
        2.0,
        "changes CI workflow definitions",
        path_pattern=_p(r"(\.github/workflows/|\.circleci/|\.gitlab-ci\.yml|Jenkinsfile|\.buildkite/)"),
        path_only=True,
    ),
    # --- lint / types -------------------------------------------------------
    Rule(
        TaskCategory.LINT_TYPE_FIX,
        3.0,
        "title is about lint or type errors",
        title_pattern=_p(
            r"\b(lint|linting|eslint|ruff|flake8|mypy|tsc|type ?(errors?|annotations?|hints?)|"
            r"formatting|prettier|black|gofmt)\b"
        ),
    ),
    Rule(TaskCategory.LINT_TYPE_FIX, 1.5, "labelled lint/types", labels=("lint", "types", "style")),
    # --- documentation ------------------------------------------------------
    Rule(
        TaskCategory.DOCUMENTATION,
        3.0,
        "title is about documentation",
        title_pattern=_p(r"\b(docs?|documentation|readme|changelog|runbook|comments?|typos?)\b"),
    ),
    Rule(
        TaskCategory.DOCUMENTATION,
        2.5,
        "only documentation files changed",
        path_pattern=_p(r"(\.mdx?|\.rst|\.txt)$|(^|/)docs?/"),
        path_only=True,
    ),
    Rule(
        TaskCategory.DOCUMENTATION,
        1.5,
        "labelled documentation",
        labels=("documentation", "docs"),
    ),
    # --- migrations ---------------------------------------------------------
    Rule(
        TaskCategory.API_MIGRATION,
        3.0,
        "title describes migrating an API surface",
        title_pattern=_p(
            r"\b(migrate|port|move|switch|convert)\b.*\b(endpoint|api|route|handler|schema|"
            r"contract|v\d|graphql|rest)\b"
        ),
    ),
    Rule(
        TaskCategory.FRAMEWORK_MIGRATION,
        3.0,
        "title describes a framework migration",
        title_pattern=_p(
            r"\b(migrate|port|move|upgrade)\b.*\b(react|vue|angular|django|rails|spring|"
            r"webpack|vite|jest|vitest|pytest|python \d|node \d)\b"
        ),
    ),
    Rule(
        TaskCategory.DATABASE_MIGRATION,
        3.0,
        "title describes a schema change",
        title_pattern=_p(
            r"\b(migration|schema|column|table|index|backfill|constraint|bigint|"
            r"nullable)\b"
        ),
    ),
    Rule(
        TaskCategory.DATABASE_MIGRATION,
        2.0,
        "changes migration files",
        path_pattern=_p(r"(^|/)(migrations?|alembic|db/migrate)/"),
        path_only=True,
    ),
    # --- security -----------------------------------------------------------
    Rule(
        TaskCategory.SECURITY_FIX,
        3.0,
        "title references a vulnerability or authorization issue",
        title_pattern=_p(
            r"\b(security|vulnerabilit\w+|cve-|ghsa-|advisory|xss|csrf|sqli|"
            r"auth(oriz|entic)\w*|secret|token leak)\b"
        ),
    ),
    Rule(TaskCategory.SECURITY_FIX, 2.0, "labelled security", labels=("security", "vulnerability")),
    # --- observability / perf ----------------------------------------------
    Rule(
        TaskCategory.OBSERVABILITY,
        3.0,
        "title is about logging, metrics or tracing",
        title_pattern=_p(
            r"\b(logging|logs?|metrics?|tracing|spans?|telemetry|instrument\w*|"
            r"observability|alert|dashboard|monitor\w*)\b"
        ),
    ),
    Rule(
        TaskCategory.PERFORMANCE,
        3.0,
        "title is about performance",
        title_pattern=_p(
            r"\b(performance|perf|latency|p9\d|slow|speed ?up|optimi[sz]\w+|cache|"
            r"caching|n\+1|throughput|memory)\b"
        ),
    ),
    # --- infra / config -----------------------------------------------------
    Rule(
        TaskCategory.INFRASTRUCTURE,
        3.0,
        "title is about infrastructure",
        title_pattern=_p(
            r"\b(terraform|kubernetes|k8s|helm|autoscal\w+|node pool|cluster|iam|"
            r"infra\w*|deployment manifest)\b"
        ),
    ),
    Rule(
        TaskCategory.INFRASTRUCTURE,
        2.0,
        "changes infrastructure definitions",
        path_pattern=_p(r"(\.tf|\.tfvars)$|(^|/)(infra|k8s|kubernetes|helm|terraform)/"),
        path_only=True,
    ),
    Rule(
        TaskCategory.CONFIGURATION,
        2.5,
        "title is a configuration or feature-flag change",
        title_pattern=_p(r"\b(config\w*|feature flag|flag|toggle|env var|settings?|rate limit)\b"),
    ),
    Rule(
        TaskCategory.CONFIGURATION,
        2.0,
        "only configuration files changed",
        path_pattern=_p(r"(^|/)config/|\.(ya?ml|toml|ini|env|properties)$|flags?\.json$"),
        path_only=True,
    ),
    # --- architecture / refactor / feature / bug ---------------------------
    Rule(
        TaskCategory.ARCHITECTURE,
        3.5,
        "title describes an architectural change",
        title_pattern=_p(
            r"\b(architectur\w+|re-?architect|split .* into|extract .* service|consolidat\w+|"
            r"rewrite|redesign|decouple|monolith|outbox pattern|rfc)\b"
        ),
    ),
    Rule(
        TaskCategory.REFACTORING,
        2.5,
        "title describes a refactor",
        title_pattern=_p(r"\b(refactor\w*|clean ?up|simplif\w+|dedupe|deduplicat\w+|rename)\b"),
    ),
    Rule(
        TaskCategory.RELEASE,
        3.0,
        "title is a release chore",
        title_pattern=_p(r"\b(release|bump version|changelog|publish|tag) \b|\brelease\b"),
    ),
    Rule(
        TaskCategory.BUG_FIX,
        2.0,
        "title describes fixing incorrect behaviour",
        title_pattern=_p(
            r"\b(fix|fixes|bug|regression|crash|error|exception|incorrect|wrong|"
            r"off-by-one|null|undefined|handle)\b"
        ),
    ),
    Rule(TaskCategory.BUG_FIX, 1.5, "labelled bug", labels=("bug", "defect", "regression")),
    Rule(
        TaskCategory.FEATURE,
        2.0,
        "title introduces new user-facing capability",
        title_pattern=_p(r"\b(add|implement|introduce|support|enable|build)\b"),
    ),
    Rule(TaskCategory.FEATURE, 1.5, "labelled feature", labels=("feature", "enhancement")),
)

_REVERT_TITLE = _p(r"^revert\b")


class RuleClassifier:
    """Weighted-evidence classifier over observable pull request signals."""

    method = ClassificationMethod.RULES

    def __init__(self, rules: Sequence[Rule] = RULES) -> None:
        self._rules = tuple(rules)

    def classify(self, pull: PullRequest) -> Classification:
        title = pull.title
        body = pull.body
        labels = tuple(label.lower() for label in pull.labels)
        paths = tuple(item.path for item in pull.changed_files)

        if _REVERT_TITLE.search(title):
            return Classification(
                category=TaskCategory.BUG_FIX,
                confidence=0.75,
                signals=("title is a revert of a previous change",),
            )

        scores: dict[TaskCategory, float] = {}
        signals: dict[TaskCategory, list[str]] = {}

        for rule in self._rules:
            matched = False
            if rule.title_pattern is not None and rule.title_pattern.search(title):
                matched = True
            elif rule.body_pattern is not None and rule.body_pattern.search(body):
                matched = True
            elif rule.labels and any(label in rule.labels for label in labels):
                matched = True
            elif rule.path_pattern is not None and paths:
                if rule.path_only:
                    matched = all(rule.path_pattern.search(path) for path in paths)
                else:
                    matched = any(rule.path_pattern.search(path) for path in paths)
            if not matched:
                continue
            scores[rule.category] = scores.get(rule.category, 0.0) + rule.weight
            signals.setdefault(rule.category, []).append(rule.label)

        if not scores:
            return Classification(
                category=TaskCategory.UNCLASSIFIED,
                confidence=0.0,
                signals=(),
                method=ClassificationMethod.UNRESOLVED,
            )

        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0].value))
        best_category, best_score = ranked[0]
        runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
        total = sum(scores.values())
        # Confidence blends share-of-evidence with margin over the runner-up, so a
        # PR matching two categories equally is reported as genuinely uncertain.
        share = best_score / total if total else 0.0
        margin = (best_score - runner_up) / best_score if best_score else 0.0
        confidence = round(min(1.0, 0.55 * share + 0.45 * margin + 0.1), 4)
        return Classification(
            category=best_category,
            confidence=confidence,
            signals=tuple(signals.get(best_category, ())),
        )
