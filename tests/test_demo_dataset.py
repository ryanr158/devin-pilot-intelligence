"""The demo dataset must be raw engineering activity, never baked-in conclusions."""

from __future__ import annotations

from dataclasses import fields

from devin_pilot.demo.source import DemoSource
from devin_pilot.demo.synthetic import (
    DEMO_ORGANIZATION,
    RepositorySpec,
    SyntheticOrganizationSpec,
    default_repository_specs,
    generate_demo_dataset,
)
from devin_pilot.models.source import SourceDataset, SourceKind


def test_generation_is_deterministic_for_a_seed() -> None:
    spec = SyntheticOrganizationSpec(seed=99, repositories=default_repository_specs()[:2])

    first = generate_demo_dataset(spec)
    second = generate_demo_dataset(spec)

    assert [(p.repository, p.number, p.title) for p in first.pull_requests] == [
        (p.repository, p.number, p.title) for p in second.pull_requests
    ]


def test_different_seeds_produce_different_history() -> None:
    repos = default_repository_specs()[:2]
    first = generate_demo_dataset(SyntheticOrganizationSpec(seed=1, repositories=repos))
    second = generate_demo_dataset(SyntheticOrganizationSpec(seed=2, repositories=repos))

    assert [p.title for p in first.pull_requests] != [p.title for p in second.pull_requests]


def test_dataset_is_labelled_synthetic_with_no_real_org_claim() -> None:
    dataset = generate_demo_dataset(
        SyntheticOrganizationSpec(repositories=default_repository_specs()[:1])
    )

    assert dataset.source is SourceKind.SYNTHETIC
    assert dataset.organization == DEMO_ORGANIZATION
    assert any("No real organization data" in note for note in dataset.notes)


def test_dataset_carries_only_raw_activity_fields() -> None:
    """No suitability/score/recommendation field may exist on the raw input model."""
    banned = ("suitability", "score", "recommend", "opportunity", "verdict", "priority")
    for name in SourceDataset.model_fields:
        assert not any(word in name for word in banned)
    for name in {field.name for field in fields(RepositorySpec)}:
        assert not any(word in name for word in banned)


def test_activity_looks_like_real_engineering_history() -> None:
    dataset = generate_demo_dataset(
        SyntheticOrganizationSpec(repositories=default_repository_specs()[:3])
    )

    assert len(dataset.repositories) == 3
    assert len(dataset.pull_requests) > 50
    assert dataset.issues
    assert dataset.contributors

    merged = [pull for pull in dataset.pull_requests if pull.is_merged]
    assert 0 < len(merged) < len(dataset.pull_requests)  # not every PR lands
    assert any(pull.reviews for pull in merged)
    assert any(pull.comments for pull in dataset.pull_requests)
    assert any(pull.changed_files for pull in dataset.pull_requests)
    assert any(pull.commits for pull in dataset.pull_requests)
    assert any(pull.linked_issue_number is not None for pull in dataset.pull_requests)
    assert any(pull.author_is_bot for pull in dataset.pull_requests)
    assert all(pull.created_at <= dataset.collected_at for pull in dataset.pull_requests)


def test_reverts_are_recorded_on_both_sides() -> None:
    dataset = generate_demo_dataset(
        SyntheticOrganizationSpec(seed=7, repositories=default_repository_specs())
    )

    reverting = [p for p in dataset.pull_requests if p.reverts_pr_number is not None]
    reverted = {(p.repository, p.number) for p in dataset.pull_requests if p.was_reverted}
    assert reverting
    assert all((p.repository, p.reverts_pr_number) in reverted for p in reverting)


def test_repository_infrastructure_varies_across_the_org() -> None:
    dataset = generate_demo_dataset(
        SyntheticOrganizationSpec(repositories=default_repository_specs())
    )

    ci = {repo.infrastructure.has_ci for repo in dataset.repositories}
    tests = {repo.infrastructure.has_tests for repo in dataset.repositories}
    assert ci == {True, False}
    assert tests == {True, False}


def test_demo_source_lists_and_filters_repositories() -> None:
    source = DemoSource(
        SyntheticOrganizationSpec(repositories=default_repository_specs()[:3])
    )
    names = list(source.list_repositories(DEMO_ORGANIZATION))
    assert len(names) == 3

    dataset = source.collect(repositories=[names[0]])
    assert [repo.name for repo in dataset.repositories] == [names[0]]
    assert {pull.repository for pull in dataset.pull_requests} == {names[0]}
    assert {issue.repository for issue in dataset.issues} <= {names[0]}


def test_demo_source_reports_progress() -> None:
    seen: list[float] = []
    DemoSource(
        SyntheticOrganizationSpec(repositories=default_repository_specs()[:1])
    ).collect(progress=lambda _message, fraction: seen.append(fraction))

    assert seen[0] < seen[-1] == 1.0
