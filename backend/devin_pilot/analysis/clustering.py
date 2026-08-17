"""Task pattern discovery.

Patterns are *discovered*, not declared. The seed taxonomy only partitions the search
space; within each partition, tasks are clustered by TF-IDF cosine similarity over
normalized titles, bodies, changed paths and labels. That is what separates, inside a
single category, "bump a lockfile" from "upgrade a framework major version", and it
lets unclassified work still form a named pattern of its own.

The clustering implementation is swappable: any object satisfying
:class:`PatternDiscoverer` can replace :class:`AgglomerativePatternDiscoverer`
(embeddings, an LLM grouper, a different linkage), and the rest of the pipeline is
unaffected.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import numpy as np
from numpy.typing import NDArray
from sklearn.cluster import AgglomerativeClustering
from sklearn.feature_extraction.text import TfidfVectorizer

from devin_pilot.analysis.metrics import compute_pattern_metrics
from devin_pilot.analysis.text import STOPWORDS, keywords, title_shape
from devin_pilot.config import AnalysisSettings
from devin_pilot.logging_config import get_logger
from devin_pilot.models.task import (
    ClassificationMethod,
    TaskCategory,
    TaskObservation,
    TaskPattern,
)

logger = get_logger(__name__)

CATEGORY_LABELS: dict[TaskCategory, str] = {
    TaskCategory.DEPENDENCY_UPGRADE: "Dependency upgrades",
    TaskCategory.BUG_FIX: "Bug fixes",
    TaskCategory.TEST_COVERAGE: "Test coverage expansion",
    TaskCategory.DOCUMENTATION: "Documentation maintenance",
    TaskCategory.API_MIGRATION: "API migrations",
    TaskCategory.FRAMEWORK_MIGRATION: "Framework migrations",
    TaskCategory.REFACTORING: "Refactoring",
    TaskCategory.CI_FIX: "CI failure resolution",
    TaskCategory.LINT_TYPE_FIX: "Lint and type fixes",
    TaskCategory.CONFIGURATION: "Configuration changes",
    TaskCategory.OBSERVABILITY: "Observability instrumentation",
    TaskCategory.PERFORMANCE: "Performance optimization",
    TaskCategory.SECURITY_FIX: "Security fixes",
    TaskCategory.FEATURE: "Feature development",
    TaskCategory.INFRASTRUCTURE: "Infrastructure changes",
    TaskCategory.DATABASE_MIGRATION: "Database migrations",
    TaskCategory.ARCHITECTURE: "Architecture redesign",
    TaskCategory.RELEASE: "Release chores",
    TaskCategory.UNCLASSIFIED: "Uncategorized recurring work",
}


@dataclass(frozen=True)
class DiscoveryResult:
    patterns: tuple[TaskPattern, ...]
    unpatterned_task_keys: tuple[str, ...]
    notes: tuple[str, ...] = ()


class PatternDiscoverer(Protocol):
    """The seam that makes pattern discovery replaceable."""

    def discover(
        self,
        tasks: Sequence[TaskObservation],
        window_start: datetime,
        window_end: datetime,
    ) -> DiscoveryResult: ...


class AgglomerativePatternDiscoverer:
    """TF-IDF + agglomerative clustering, applied per seed category."""

    def __init__(self, settings: AnalysisSettings) -> None:
        self._settings = settings

    # ------------------------------------------------------------------ public
    def discover(
        self,
        tasks: Sequence[TaskObservation],
        window_start: datetime,
        window_end: datetime,
    ) -> DiscoveryResult:
        by_category: dict[TaskCategory, list[TaskObservation]] = {}
        for task in tasks:
            by_category.setdefault(task.category, []).append(task)

        patterns: list[TaskPattern] = []
        unpatterned: list[str] = []
        notes: list[str] = []

        for category, group in sorted(by_category.items(), key=lambda item: item[0].value):
            if len(group) < self._settings.min_tasks_per_pattern:
                unpatterned.extend(task.key for task in group)
                continue
            clusters, similarities = self._cluster(group)
            minimum = self._settings.min_tasks_per_pattern
            limit = self._settings.max_patterns_per_category

            kept: list[tuple[list[TaskObservation], float]] = [
                (cluster, similarity)
                for cluster, similarity in zip(clusters, similarities, strict=True)
                if len(cluster) >= minimum
            ][:limit]
            kept_keys = {task.key for cluster, _ in kept for task in cluster}
            # Tasks whose cluster was too small (or beyond the per-category limit) are
            # pooled rather than dropped: the work still happened, and silently losing
            # it would understate the organization's effort totals.
            residual = [task for task in group if task.key not in kept_keys]

            for index, (cluster, similarity) in enumerate(kept):
                patterns.append(
                    self._build_pattern(
                        category=category,
                        cluster=cluster,
                        cluster_index=index,
                        title_similarity=similarity,
                        window_start=window_start,
                        window_end=window_end,
                    )
                )

            if len(residual) >= minimum:
                patterns.append(
                    self._build_pattern(
                        category=category,
                        cluster=residual,
                        cluster_index=len(kept),
                        title_similarity=self._mean_similarity(residual),
                        window_start=window_start,
                        window_end=window_end,
                        residual=True,
                    )
                )
                if kept:
                    notes.append(
                        f"{CATEGORY_LABELS[category]}: {len(residual)} tasks were too varied "
                        "to form their own sub-pattern and are grouped as mixed work."
                    )
            else:
                unpatterned.extend(task.key for task in residual)

        # Truncate by effort, not by task count: 200 one-line doc edits matter less
        # than 20 migrations, and the ranking downstream cares about recoverable hours.
        patterns.sort(key=lambda pattern: -pattern.metrics.estimated_annual_hours)
        if len(patterns) > self._settings.max_patterns:
            dropped = patterns[self._settings.max_patterns :]
            notes.append(
                f"{len(dropped)} low-effort patterns omitted (max_patterns="
                f"{self._settings.max_patterns})."
            )
            for pattern in dropped:
                unpatterned.extend(pattern.task_keys)
            patterns = patterns[: self._settings.max_patterns]

        return DiscoveryResult(
            patterns=tuple(patterns),
            unpatterned_task_keys=tuple(unpatterned),
            notes=tuple(notes),
        )

    # ------------------------------------------------------------------ internals
    def _vectorize(self, tasks: Sequence[TaskObservation]) -> NDArray[np.float64] | None:
        texts = [task.text for task in tasks]
        if len(texts) < 2 or not any(text.strip() for text in texts):
            return None
        vectorizer = TfidfVectorizer(
            stop_words=sorted(STOPWORDS),
            min_df=1,
            # No max_df pruning: a term shared by every task in a category is exactly
            # the repetition signal we are trying to measure, so dropping it would make
            # the most repetitive work look the least similar.
            sublinear_tf=True,
            ngram_range=(1, 2),
        )
        try:
            matrix = vectorizer.fit_transform(texts)
        except ValueError:  # every term pruned; nothing to cluster on
            return None
        dense: NDArray[np.float64] = matrix.toarray().astype(np.float64)
        norms = np.linalg.norm(dense, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        normalized: NDArray[np.float64] = dense / norms
        return normalized

    def _cluster(
        self, tasks: Sequence[TaskObservation]
    ) -> tuple[list[list[TaskObservation]], list[float]]:
        vectors = self._vectorize(tasks)
        if vectors is None:
            return [list(tasks)], [0.0]

        distance_threshold = 1.0 - self._settings.cluster_similarity_threshold
        model = AgglomerativeClustering(
            n_clusters=None,
            distance_threshold=distance_threshold,
            metric="cosine",
            linkage="average",
        )
        try:
            labels = model.fit_predict(vectors)
        except ValueError:  # pragma: no cover - degenerate input
            return [list(tasks)], [0.0]

        grouped: dict[int, list[int]] = {}
        for position, label in enumerate(labels):
            grouped.setdefault(int(label), []).append(position)

        clusters: list[list[TaskObservation]] = []
        similarities: list[float] = []
        for _, positions in sorted(grouped.items(), key=lambda item: -len(item[1])):
            clusters.append([tasks[position] for position in positions])
            similarities.append(self._intra_similarity(vectors[positions]))
        return clusters, similarities

    @staticmethod
    def _intra_similarity(vectors: NDArray[np.float64]) -> float:
        if vectors.shape[0] < 2:
            return 1.0
        similarity = vectors @ vectors.T
        upper = similarity[np.triu_indices(vectors.shape[0], k=1)]
        return float(round(np.clip(upper.mean(), 0.0, 1.0), 4))

    def _mean_similarity(self, tasks: Sequence[TaskObservation]) -> float:
        vectors = self._vectorize(tasks)
        if vectors is None:
            return 0.0
        return self._intra_similarity(vectors)

    def _build_pattern(
        self,
        *,
        category: TaskCategory,
        cluster: Sequence[TaskObservation],
        cluster_index: int,
        title_similarity: float,
        window_start: datetime,
        window_end: datetime,
        residual: bool = False,
    ) -> TaskPattern:
        metrics = compute_pattern_metrics(
            cluster,
            window_start=window_start,
            window_end=window_end,
            title_similarity=title_similarity,
        )
        cluster_keywords = keywords([task.text for task in cluster], limit=6)
        name = (
            f"{CATEGORY_LABELS.get(category, category.value)}: mixed work"
            if residual
            else self._name_pattern(category, cluster, cluster_keywords, cluster_index)
        )
        repositories = ", ".join(metrics.repositories[:3])
        if len(metrics.repositories) > 3:
            repositories += f" +{len(metrics.repositories) - 3} more"
        summary = (
            f"{metrics.task_count} historical tasks across {len(metrics.repositories)} "
            f"repositories ({repositories}); median {metrics.median_files_changed:g} files "
            f"and {metrics.median_task_hours:g}h of engineering time per task."
        )
        pattern_id = f"{category.value}-{'mixed' if residual else cluster_index}"
        return TaskPattern(
            id=pattern_id,
            name=name,
            summary=summary,
            dominant_category=category,
            category_purity=self._purity(cluster, category),
            keywords=cluster_keywords,
            task_keys=tuple(task.key for task in cluster),
            metrics=metrics,
            named_by=ClassificationMethod.RULES,
        )

    @staticmethod
    def _purity(cluster: Sequence[TaskObservation], category: TaskCategory) -> float:
        if not cluster:
            return 0.0
        matching = sum(1 for task in cluster if task.category is category)
        return round(matching / len(cluster), 4)

    @staticmethod
    def _name_pattern(
        category: TaskCategory,
        cluster: Sequence[TaskObservation],
        cluster_keywords: Sequence[str],
        cluster_index: int,
    ) -> str:
        base = CATEGORY_LABELS.get(category, category.value.replace("_", " ").title())
        if cluster_index == 0 and category is not TaskCategory.UNCLASSIFIED:
            return base
        descriptor = ", ".join(cluster_keywords[:3])
        if not descriptor:
            shapes = [title_shape(task.title) for task in cluster[:3]]
            descriptor = shapes[0] if shapes else f"variant {cluster_index + 1}"
        if category is TaskCategory.UNCLASSIFIED:
            return f"Recurring work: {descriptor}"
        return f"{base}: {descriptor}"
