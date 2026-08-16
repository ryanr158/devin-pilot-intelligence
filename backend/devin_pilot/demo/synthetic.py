"""Generate a synthetic but realistic engineering organization.

Design goals:

* **Raw, not curated.** The generator emits pull requests, issues, reviews and CI
  results. It never emits categories, scores or opportunities -- the analyzer has to
  discover those, so the demo exercises the real pipeline.
* **Deterministic.** A seed produces a byte-identical dataset, so tests can assert on
  analysis output.
* **Honest.** It includes work that an agent should *not* be given (architecture
  splits, ambiguous features) and repositories that are not agent-ready (no CI, no
  tests), so the product has something real to say no to.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from devin_pilot.demo.archetypes import ARCHETYPES_BY_KEY, WorkArchetype
from devin_pilot.logging_config import get_logger
from devin_pilot.models.source import (
    CIStatus,
    Comment,
    Contributor,
    Issue,
    PullRequest,
    PullRequestCommit,
    PullRequestFile,
    Repository,
    RepositoryInfrastructure,
    Review,
    ReviewState,
    SourceDataset,
    SourceKind,
)

logger = get_logger(__name__)

DEMO_ORGANIZATION = "northwind-labs"

_EXTENSIONS = {
    "TypeScript": "ts",
    "JavaScript": "js",
    "Python": "py",
    "Go": "go",
    "Ruby": "rb",
    "Java": "java",
}

_ENGINEERS = (
    "amara.okafor",
    "l.zhang",
    "j.martinez",
    "priya.raman",
    "tom.becker",
    "s.ivanova",
    "d.oyelaran",
    "m.tanaka",
    "e.nowak",
    "carla.mendes",
    "n.haddad",
    "r.olsen",
    "k.desai",
    "f.almeida",
    "b.kowalczyk",
    "h.nguyen",
    "w.mbeki",
    "g.rossi",
    "a.silva",
    "y.kimura",
    "p.novak",
    "c.dubois",
    "i.petrov",
    "o.adeyemi",
    "v.rao",
    "z.hassan",
    "t.lindqvist",
    "m.oconnell",
    "j.park",
    "s.bergmann",
    "l.moreau",
    "d.kaczmarek",
    "r.fernandes",
    "e.varga",
    "n.schmidt",
    "u.yilmaz",
    "q.chen",
    "b.andersson",
    "f.rossi",
    "k.mwangi",
)
_BOTS = ("dependabot[bot]", "renovate[bot]")


@dataclass(frozen=True)
class RepositorySpec:
    """A synthetic repository and the mix of work that happens in it."""

    name: str
    description: str
    language: str
    topics: tuple[str, ...]
    activity: float = 1.0
    team_size: int = 6
    infrastructure: RepositoryInfrastructure = RepositoryInfrastructure(
        has_ci=True,
        has_tests=True,
        has_lint_config=True,
        has_type_checking=True,
        has_setup_docs=True,
        has_dependency_manifest=True,
        has_containerization=True,
        test_file_ratio=0.28,
    )
    archetype_weights: dict[str, float] = field(default_factory=dict)


_WEAK_INFRA = RepositoryInfrastructure(
    has_ci=False,
    has_tests=False,
    has_lint_config=False,
    has_type_checking=False,
    has_setup_docs=True,
    has_dependency_manifest=True,
    has_containerization=False,
    test_file_ratio=0.0,
)
_PARTIAL_INFRA = RepositoryInfrastructure(
    has_ci=True,
    has_tests=True,
    has_lint_config=False,
    has_type_checking=False,
    has_setup_docs=False,
    has_dependency_manifest=True,
    has_containerization=False,
    test_file_ratio=0.09,
)


@dataclass(frozen=True)
class SyntheticOrganizationSpec:
    """Top-level knobs for the synthetic organization."""

    organization: str = DEMO_ORGANIZATION
    seed: int = 20240517
    lookback_days: int = 540
    repositories: tuple[RepositorySpec, ...] = ()


def default_repository_specs() -> tuple[RepositorySpec, ...]:
    """Ten repositories with deliberately different engineering characters."""
    return (
        RepositorySpec(
            name="payments-service",
            description="Core payments API: charges, refunds, payouts.",
            language="TypeScript",
            topics=("payments", "api", "critical"),
            activity=1.4,
            team_size=8,
            archetype_weights={
                "dependency_upgrade": 1.6,
                "api_migration": 2.2,
                "test_coverage": 1.3,
                "bug_fix": 1.2,
                "architecture": 0.5,
            },
        ),
        RepositorySpec(
            name="identity-service",
            description="Authentication, sessions and access control.",
            language="Go",
            topics=("auth", "security"),
            activity=1.0,
            team_size=6,
            archetype_weights={
                "security_fix": 2.4,
                "dependency_upgrade": 1.2,
                "observability": 1.4,
                "feature": 0.8,
            },
        ),
        RepositorySpec(
            name="ledger-core",
            description="Double-entry ledger and settlement engine.",
            language="Java",
            topics=("ledger", "accounting"),
            activity=0.9,
            team_size=7,
            infrastructure=_PARTIAL_INFRA,
            archetype_weights={
                "database_migration": 2.6,
                "performance": 1.8,
                "architecture": 1.6,
                "test_coverage": 1.5,
                "dependency_upgrade": 0.7,
            },
        ),
        RepositorySpec(
            name="web-dashboard",
            description="Customer-facing dashboard (React).",
            language="TypeScript",
            topics=("frontend", "react"),
            activity=1.3,
            team_size=9,
            archetype_weights={
                "dependency_upgrade": 2.0,
                "lint_type_fix": 2.2,
                "feature": 1.5,
                "test_coverage": 1.2,
                "documentation": 0.8,
            },
        ),
        RepositorySpec(
            name="notification-worker",
            description="Email/SMS/webhook fan-out workers.",
            language="Python",
            topics=("workers", "queue"),
            activity=0.8,
            team_size=4,
            archetype_weights={
                "ci_fix": 2.4,
                "observability": 1.8,
                "dependency_upgrade": 1.3,
                "bug_fix": 1.2,
            },
        ),
        RepositorySpec(
            name="search-indexer",
            description="Indexing pipeline and query service.",
            language="Python",
            topics=("search", "pipeline"),
            activity=0.7,
            team_size=5,
            archetype_weights={
                "performance": 2.0,
                "test_coverage": 1.6,
                "dependency_upgrade": 1.1,
                "documentation": 0.7,
            },
        ),
        RepositorySpec(
            name="internal-tools",
            description="Back-office scripts and admin tooling.",
            language="Python",
            topics=("internal",),
            activity=0.6,
            team_size=3,
            infrastructure=_WEAK_INFRA,
            archetype_weights={
                "configuration": 2.0,
                "bug_fix": 1.4,
                "documentation": 1.6,
                "dependency_upgrade": 0.9,
            },
        ),
        RepositorySpec(
            name="platform-infra",
            description="Terraform and Kubernetes manifests.",
            language="Go",
            topics=("infra", "terraform"),
            activity=0.8,
            team_size=4,
            infrastructure=_PARTIAL_INFRA,
            archetype_weights={
                "infrastructure": 3.0,
                "configuration": 1.8,
                "documentation": 1.2,
                "dependency_upgrade": 0.8,
                "test_coverage": 0.4,
            },
        ),
        RepositorySpec(
            name="api-gateway",
            description="Edge gateway, routing and rate limiting.",
            language="Go",
            topics=("gateway", "edge"),
            activity=0.9,
            team_size=5,
            archetype_weights={
                "api_migration": 1.8,
                "configuration": 1.5,
                "observability": 1.4,
                "dependency_upgrade": 1.2,
            },
        ),
        RepositorySpec(
            name="docs-site",
            description="Public developer documentation.",
            language="JavaScript",
            topics=("docs",),
            activity=0.7,
            team_size=3,
            archetype_weights={
                "documentation": 4.0,
                "dependency_upgrade": 1.4,
                "lint_type_fix": 1.0,
                "release": 1.2,
            },
        ),
    )


def generate_demo_dataset(spec: SyntheticOrganizationSpec | None = None) -> SourceDataset:
    """Generate the demo dataset. Deterministic for a given spec."""
    spec = spec or SyntheticOrganizationSpec(repositories=default_repository_specs())
    repositories = spec.repositories or default_repository_specs()
    rng = random.Random(spec.seed)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    window_start = now - timedelta(days=spec.lookback_days)

    repos: list[Repository] = []
    pull_requests: list[PullRequest] = []
    issues: list[Issue] = []
    reverted_numbers: set[tuple[str, int]] = set()

    for repo_index, repo_spec in enumerate(repositories):
        repos.append(_build_repository(repo_spec, repo_index, window_start, now))
        team = _team_for(repo_spec, rng)
        number = 100 + rng.randrange(50)
        repo_prs: list[PullRequest] = []

        for archetype_key, archetype in ARCHETYPES_BY_KEY.items():
            weight = repo_spec.archetype_weights.get(archetype_key, 1.0)
            expected = (
                archetype.per_year_per_repo
                * weight
                * repo_spec.activity
                * (spec.lookback_days / 365.0)
            )
            count = _poisson(rng, expected)
            for _ in range(count):
                number += rng.randrange(1, 4)
                created_at = _random_datetime(rng, window_start, now)
                pull, issue = _build_pull_request(
                    rng=rng,
                    repo_spec=repo_spec,
                    archetype=archetype,
                    number=number,
                    created_at=created_at,
                    team=team,
                    now=now,
                )
                repo_prs.append(pull)
                if issue is not None:
                    issues.append(issue)
                if (
                    pull.is_merged
                    and rng.random() < archetype.revert_rate
                    and pull.merged_at is not None
                    and pull.merged_at < now - timedelta(days=2)
                ):
                    number += rng.randrange(1, 4)
                    repo_prs.append(
                        _build_revert(rng, repo_spec, pull, number, team, now)
                    )
                    reverted_numbers.add((repo_spec.name, pull.number))

        pull_requests.extend(repo_prs)
        issues.extend(_build_standalone_issues(rng, repo_spec, window_start, now))

    # A revert is only observable *after* the fact, so it is stamped last.
    pull_requests = [
        pull.model_copy(update={"was_reverted": True})
        if (pull.repository, pull.number) in reverted_numbers
        else pull
        for pull in pull_requests
    ]
    pull_requests.sort(key=lambda pull: pull.created_at)

    contributors = _contributors(pull_requests)
    logger.info(
        "Generated demo dataset: %d repositories, %d pull requests, %d issues",
        len(repos),
        len(pull_requests),
        len(issues),
    )
    return SourceDataset(
        organization=spec.organization,
        collected_at=now,
        source=SourceKind.SYNTHETIC,
        repositories=tuple(repos),
        pull_requests=tuple(pull_requests),
        issues=tuple(issues),
        contributors=contributors,
        truncated=False,
        notes=(
            "Synthetic dataset generated locally for demo mode "
            f"(seed={spec.seed}, window={spec.lookback_days}d). No real organization data.",
        ),
    )


# --------------------------------------------------------------------------- helpers
def _build_repository(
    spec: RepositorySpec, index: int, window_start: datetime, now: datetime
) -> Repository:
    return Repository(
        id=f"demo-{index + 1}",
        name=spec.name,
        full_name=f"{DEMO_ORGANIZATION}/{spec.name}",
        description=spec.description,
        primary_language=spec.language,
        topics=spec.topics,
        default_branch="main",
        stars=40 + index * 7,
        open_issue_count=8 + index * 3,
        size_kb=12_000 + index * 3_500,
        created_at=window_start - timedelta(days=900 - index * 30),
        pushed_at=now - timedelta(hours=index + 1),
        infrastructure=spec.infrastructure,
    )


def _team_for(spec: RepositorySpec, rng: random.Random) -> tuple[str, ...]:
    pool = list(_ENGINEERS)
    rng.shuffle(pool)
    return tuple(pool[: max(2, spec.team_size)])


def _poisson(rng: random.Random, mean: float) -> int:
    """Knuth's sampler: fine for the small means we use, and seed-reproducible."""
    if mean <= 0:
        return 0
    limit = 2.718281828459045 ** -mean
    product = 1.0
    count = 0
    while True:
        product *= rng.random()
        if product <= limit:
            return count
        count += 1
        if count > 400:  # pragma: no cover - guard against pathological means
            return count


def _random_datetime(rng: random.Random, start: datetime, end: datetime) -> datetime:
    span = int((end - start).total_seconds())
    offset = rng.randrange(max(1, span))
    stamp = start + timedelta(seconds=offset)
    # Push activity into working hours on weekdays; engineering data is not uniform.
    if stamp.weekday() >= 5:
        stamp -= timedelta(days=2)
    hour = rng.choice((9, 10, 11, 12, 13, 14, 15, 16, 17, 18))
    return stamp.replace(hour=hour, minute=rng.randrange(60), second=0, microsecond=0)


def _skewed(rng: random.Random, low: float, high: float) -> float:
    """Sample with a right skew, which is how engineering durations behave."""
    unit: float = rng.random() ** 1.9
    return low + (high - low) * unit


def _render(rng: random.Random, template: str, tokens: dict[str, tuple[str, ...]]) -> str:
    values = {key: rng.choice(options) for key, options in tokens.items()}
    major = rng.randrange(1, 19)
    minor = rng.randrange(0, 20)
    patch = rng.randrange(0, 12)
    values.setdefault("name", rng.choice(("handler", "client", "service", "mapper", "worker")))
    values["v1"] = f"{major}.{minor}.{patch}"
    values["v2"] = f"{major}.{minor + 1}.{rng.randrange(0, 9)}"
    values["code"] = f"{rng.randrange(1000, 9999)}-{rng.randrange(1000, 9999)}"
    text = template
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


def _build_paths(
    rng: random.Random, archetype: WorkArchetype, spec: RepositorySpec, file_count: int
) -> tuple[PullRequestFile, ...]:
    ext = _EXTENSIONS.get(spec.language, "py")
    files: list[PullRequestFile] = []
    seen: set[str] = set()
    tokens = dict(archetype.tokens)
    guard = 0
    while len(files) < file_count and guard < file_count * 6:
        guard += 1
        template = rng.choice(archetype.path_templates)
        path = _render(rng, template, tokens).replace("{ext}", ext)
        path = path.replace("{name}", rng.choice(("handler", "client", "service", "mapper")))
        if path in seen:
            continue
        seen.add(path)
        additions = rng.randrange(*archetype.lines_per_file)
        deletions = int(additions * rng.uniform(0.1, 0.8))
        files.append(
            PullRequestFile(
                path=path,
                additions=additions,
                deletions=deletions,
                status=rng.choice(("modified", "modified", "modified", "added")),
            )
        )
    return tuple(files)


def _build_pull_request(
    *,
    rng: random.Random,
    repo_spec: RepositorySpec,
    archetype: WorkArchetype,
    number: int,
    created_at: datetime,
    team: tuple[str, ...],
    now: datetime,
) -> tuple[PullRequest, Issue | None]:
    is_bot = rng.random() < archetype.bot_author_rate
    author = rng.choice(_BOTS) if is_bot else rng.choice(team)

    title = _render(rng, rng.choice(archetype.title_templates), archetype.tokens)
    body = _render(rng, rng.choice(archetype.body_templates), archetype.tokens)

    file_count = rng.randrange(archetype.files[0], archetype.files[1] + 1)
    files = _build_paths(rng, archetype, repo_spec, file_count)
    additions = sum(item.additions for item in files)
    deletions = sum(item.deletions for item in files)

    commit_count = rng.randrange(archetype.commits[0], archetype.commits[1] + 1)
    commits = tuple(
        PullRequestCommit(
            sha=f"{rng.randrange(16**10):010x}{index:04x}",
            author=author,
            committed_at=created_at + timedelta(hours=index * rng.uniform(0.2, 3.0)),
            message=title if index == 0 else f"fixup: {title.lower()}",
        )
        for index in range(commit_count)
    )

    merged = rng.random() < archetype.merge_rate
    hours_to_merge = _skewed(rng, *archetype.hours_to_merge)
    hours_to_review = min(
        _skewed(rng, *archetype.hours_to_first_review), max(0.5, hours_to_merge * 0.8)
    )
    merged_at = created_at + timedelta(hours=hours_to_merge) if merged else None
    if merged_at is not None and merged_at > now:
        merged_at = None
        merged = False

    reviewer_count = rng.randrange(archetype.reviewers[0], archetype.reviewers[1] + 1)
    review_cycles = rng.randrange(archetype.review_cycles[0], archetype.review_cycles[1] + 1)
    reviewers = [name for name in team if name != author][:reviewer_count] or [team[0]]
    changes_requested = rng.random() < archetype.changes_requested_rate

    reviews: list[Review] = []
    review_at = created_at + timedelta(hours=hours_to_review)
    for cycle in range(review_cycles):
        for reviewer in reviewers:
            state = ReviewState.APPROVED
            if changes_requested and cycle < review_cycles - 1:
                state = ReviewState.CHANGES_REQUESTED
            elif cycle < review_cycles - 1:
                state = ReviewState.COMMENTED
            reviews.append(
                Review(
                    id=f"rv-{repo_spec.name}-{number}-{cycle}-{reviewer}",
                    author=reviewer,
                    state=state,
                    submitted_at=review_at + timedelta(hours=cycle * rng.uniform(1.0, 12.0)),
                    is_bot=False,
                )
            )

    comment_total = rng.randrange(archetype.comment_count[0], archetype.comment_count[1] + 1)
    comments = tuple(
        Comment(
            id=f"cm-{repo_spec.name}-{number}-{index}",
            author=rng.choice(reviewers + [author]),
            created_at=review_at + timedelta(hours=index * rng.uniform(0.3, 6.0)),
            body_length=rng.randrange(40, 900),
            is_bot=False,
        )
        for index in range(comment_total)
    )

    ci_present = repo_spec.infrastructure.has_ci
    if not ci_present:
        ci_status = CIStatus.NONE
        ci_runs = 0
        first_attempt = None
    else:
        passed = rng.random() < archetype.ci_pass_rate
        ci_status = CIStatus.SUCCESS if passed else CIStatus.FAILURE
        first_attempt = passed and rng.random() < archetype.ci_first_attempt_pass_rate
        ci_runs = 1 if first_attempt else rng.randrange(2, 5)

    issue: Issue | None = None
    linked_issue_number: int | None = None
    if rng.random() < archetype.linked_issue_rate:
        linked_issue_number = number - rng.randrange(1, 40)
        issue_created = created_at - timedelta(hours=_skewed(rng, *archetype.hours_issue_to_pr))
        issue = Issue(
            id=f"is-{repo_spec.name}-{linked_issue_number}",
            repository=repo_spec.name,
            number=linked_issue_number,
            title=title,
            body=body,
            author=rng.choice(team),
            labels=archetype.labels,
            created_at=issue_created,
            closed_at=merged_at,
            comment_count=rng.randrange(0, 6),
            linked_pr_number=number,
        )

    pull = PullRequest(
        id=f"pr-{repo_spec.name}-{number}",
        repository=repo_spec.name,
        number=number,
        title=title,
        body=body,
        author=author,
        author_is_bot=is_bot,
        labels=archetype.labels,
        created_at=created_at,
        merged_at=merged_at,
        closed_at=merged_at or (created_at + timedelta(hours=hours_to_merge * 1.6)),
        first_review_at=reviews[0].submitted_at if reviews else None,
        ci_status=ci_status,
        ci_run_count=ci_runs,
        ci_first_attempt_passed=first_attempt,
        additions=additions,
        deletions=deletions,
        changed_files=files,
        commits=commits,
        reviews=tuple(reviews),
        comments=comments,
        linked_issue_number=linked_issue_number,
        source=SourceKind.SYNTHETIC,
        url=f"https://github.com/{DEMO_ORGANIZATION}/{repo_spec.name}/pull/{number}",
    )
    return pull, issue


def _build_revert(
    rng: random.Random,
    repo_spec: RepositorySpec,
    original: PullRequest,
    number: int,
    team: tuple[str, ...],
    now: datetime,
) -> PullRequest:
    base = original.merged_at or original.created_at
    created_at = min(base + timedelta(hours=rng.uniform(2, 40)), now - timedelta(hours=1))
    author = rng.choice(team)
    title = f'Revert "{original.title}" (#{original.number})'
    return PullRequest(
        id=f"pr-{repo_spec.name}-{number}",
        repository=repo_spec.name,
        number=number,
        title=title,
        body=f"Reverting #{original.number}: caused a production regression.",
        author=author,
        labels=("revert",),
        created_at=created_at,
        merged_at=created_at + timedelta(hours=rng.uniform(0.3, 4.0)),
        closed_at=created_at + timedelta(hours=rng.uniform(0.3, 4.0)),
        first_review_at=created_at + timedelta(minutes=rng.randrange(10, 90)),
        ci_status=CIStatus.SUCCESS if repo_spec.infrastructure.has_ci else CIStatus.NONE,
        ci_run_count=1,
        ci_first_attempt_passed=True if repo_spec.infrastructure.has_ci else None,
        additions=original.deletions,
        deletions=original.additions,
        changed_files=original.changed_files,
        commits=(
            PullRequestCommit(
                sha=f"{rng.randrange(16**14):014x}",
                author=author,
                committed_at=created_at,
                message=title,
            ),
        ),
        reviews=(
            Review(
                id=f"rv-{repo_spec.name}-{number}-0",
                author=rng.choice(team),
                state=ReviewState.APPROVED,
                submitted_at=created_at + timedelta(minutes=rng.randrange(10, 90)),
            ),
        ),
        comments=(),
        reverts_pr_number=original.number,
        source=SourceKind.SYNTHETIC,
        url=f"https://github.com/{DEMO_ORGANIZATION}/{repo_spec.name}/pull/{number}",
    )


def _build_standalone_issues(
    rng: random.Random, spec: RepositorySpec, window_start: datetime, now: datetime
) -> list[Issue]:
    """Open/unresolved issues: demand that never became a pull request."""
    templates = (
        "Flaky test in {module} blocks deploys",
        "{module} docs are out of date",
        "Upgrade {module} dependencies (tracking)",
        "Add tests for {module} edge cases",
        "Investigate {module} latency spike",
        "Tech debt: split {module} god object",
    )
    modules = ("billing", "ledger", "auth", "search", "webhooks", "pricing", "reporting")
    count = int(12 * spec.activity) + rng.randrange(0, 8)
    issues: list[Issue] = []
    for index in range(count):
        module = rng.choice(modules)
        created = _random_datetime(rng, window_start, now)
        closed = (
            created + timedelta(hours=_skewed(rng, 12, 2000)) if rng.random() < 0.55 else None
        )
        issues.append(
            Issue(
                id=f"is-open-{spec.name}-{index}",
                repository=spec.name,
                number=9000 + index,
                title=rng.choice(templates).replace("{module}", module),
                body=f"Reported by the {module} team.",
                author=rng.choice(_ENGINEERS),
                labels=rng.choice((("bug",), ("tech-debt",), ("tests",), ("documentation",))),
                created_at=created,
                closed_at=closed if closed is None or closed < now else None,
                comment_count=rng.randrange(0, 9),
            )
        )
    return issues


def _contributors(pull_requests: list[PullRequest]) -> tuple[Contributor, ...]:
    seen: dict[str, Contributor] = {}
    for pull in pull_requests:
        seen.setdefault(pull.author, Contributor(login=pull.author, is_bot=pull.author_is_bot))
        for review in pull.reviews:
            seen.setdefault(review.author, Contributor(login=review.author))
    return tuple(sorted(seen.values(), key=lambda contributor: contributor.login))
