"""Collect a normalized :class:`SourceDataset` from a GitHub organization."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from devin_pilot.config import Settings, get_settings
from devin_pilot.errors import NotFoundError, RateLimitExceededError
from devin_pilot.integrations.base import ProgressCallback
from devin_pilot.integrations.github.client import GitHubClient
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
from devin_pilot.utils.json_tools import (
    JSONObject,
    get_array,
    get_bool,
    get_datetime,
    get_int,
    get_object,
    get_optional_str,
    get_str,
    get_str_tuple,
    nested_str,
    objects,
)

logger = get_logger(__name__)

_CI_CONFIG_PATHS = (
    ".github/workflows",
    ".circleci/config.yml",
    ".gitlab-ci.yml",
    "Jenkinsfile",
    ".buildkite",
    "azure-pipelines.yml",
)
_LINT_CONFIG_FILES = (
    ".eslintrc",
    ".eslintrc.json",
    ".eslintrc.js",
    "eslint.config.js",
    ".flake8",
    "ruff.toml",
    ".golangci.yml",
    ".rubocop.yml",
    "biome.json",
)
_TYPE_CONFIG_FILES = ("tsconfig.json", "mypy.ini", "pyrightconfig.json", ".mypy.ini")
_DEP_MANIFESTS = (
    "package.json",
    "requirements.txt",
    "pyproject.toml",
    "poetry.lock",
    "go.mod",
    "Gemfile",
    "pom.xml",
    "build.gradle",
    "Cargo.toml",
    "composer.json",
)
_CONTAINER_FILES = ("Dockerfile", "docker-compose.yml", "compose.yaml", "devcontainer.json")
_SETUP_DOCS = ("README.md", "CONTRIBUTING.md", "docs", "AGENTS.md")
_TEST_MARKERS = ("test", "spec", "__tests__")
_BOT_SUFFIXES = ("[bot]", "-bot", "_bot")
_KNOWN_BOTS = frozenset(
    {"dependabot", "renovate", "github-actions", "codecov", "snyk-bot", "mergify"}
)


def looks_like_bot(login: str) -> bool:
    lowered = login.lower()
    if lowered in _KNOWN_BOTS:
        return True
    return any(lowered.endswith(suffix) for suffix in _BOT_SUFFIXES)


def _is_test_path(path: str) -> bool:
    lowered = path.lower()
    return any(marker in lowered for marker in _TEST_MARKERS)


class GitHubCollector:
    """Turns GitHub REST payloads into the analysis pipeline's input."""

    name = "github"

    def __init__(
        self,
        client: GitHubClient | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client or GitHubClient(self._settings)

    @property
    def client(self) -> GitHubClient:
        return self._client

    # ------------------------------------------------------------------ discovery
    def list_repositories(self, organization: str) -> Sequence[str]:
        """List repositories for an org (falls back to a user account)."""
        ingest = self._settings.ingestion
        payloads: list[JSONObject] = []
        for path in (f"/orgs/{organization}/repos", f"/users/{organization}/repos"):
            try:
                payloads = list(
                    self._client.paginate(
                        path,
                        {"sort": "pushed", "direction": "desc"},
                        max_items=ingest.max_repositories * 3,
                    )
                )
                break
            except NotFoundError:
                continue
        if not payloads:
            raise NotFoundError(
                f"No repositories visible for '{organization}'. Check the name and that the "
                "token has access to it."
            )
        names: list[str] = []
        for payload in payloads:
            if get_bool(payload, "archived") and not ingest.include_archived:
                continue
            if get_bool(payload, "fork") and not ingest.include_forks:
                continue
            names.append(get_str(payload, "name"))
        return names[: ingest.max_repositories]

    # ------------------------------------------------------------------ collection
    def collect(
        self,
        organization: str,
        repositories: Sequence[str] | None = None,
        progress: ProgressCallback | None = None,
    ) -> SourceDataset:
        ingest = self._settings.ingestion
        since = datetime.now(timezone.utc) - timedelta(days=ingest.lookback_days)
        names = list(repositories) if repositories else list(self.list_repositories(organization))
        notes: list[str] = []
        truncated = False

        all_repos: list[Repository] = []
        all_prs: list[PullRequest] = []
        all_issues: list[Issue] = []
        contributors: dict[str, Contributor] = {}

        for index, name in enumerate(names):
            if progress is not None:
                progress(f"Collecting {organization}/{name}", index / max(1, len(names)))
            try:
                repo = self._collect_repository(organization, name)
                prs, pr_truncated = self._collect_pull_requests(organization, name, since)
                issues = self._collect_issues(organization, name, since)
            except NotFoundError:
                notes.append(f"Skipped {name}: not found or no access.")
                continue
            except RateLimitExceededError as exc:
                notes.append(
                    f"Stopped after {index} repositories: GitHub rate limit exhausted "
                    f"({exc})."
                )
                truncated = True
                break

            truncated = truncated or pr_truncated
            all_repos.append(repo)
            all_prs.extend(prs)
            all_issues.extend(issues)
            for pull in prs:
                contributors.setdefault(
                    pull.author, Contributor(login=pull.author, is_bot=pull.author_is_bot)
                )
                for review in pull.reviews:
                    contributors.setdefault(
                        review.author, Contributor(login=review.author, is_bot=review.is_bot)
                    )

        if progress is not None:
            progress("Collection complete", 1.0)

        notes.append(
            f"{self._client.request_count} GitHub requests, {self._client.cache_hits} cache hits."
        )
        return SourceDataset(
            organization=organization,
            collected_at=datetime.now(timezone.utc),
            source=SourceKind.GITHUB,
            repositories=tuple(all_repos),
            pull_requests=tuple(all_prs),
            issues=tuple(all_issues),
            contributors=tuple(contributors.values()),
            truncated=truncated,
            notes=tuple(notes),
        )

    # ------------------------------------------------------------------ repository
    def _collect_repository(self, org: str, name: str) -> Repository:
        payload = self._client.get_object(f"/repos/{org}/{name}")
        default_branch = get_str(payload, "default_branch", "main") or "main"
        infrastructure = self._detect_infrastructure(org, name, default_branch)
        return Repository(
            id=str(get_int(payload, "id")),
            name=get_str(payload, "name", name),
            full_name=get_str(payload, "full_name", f"{org}/{name}"),
            description=get_optional_str(payload, "description"),
            primary_language=get_optional_str(payload, "language"),
            topics=get_str_tuple(payload, "topics"),
            default_branch=default_branch,
            is_archived=get_bool(payload, "archived"),
            is_fork=get_bool(payload, "fork"),
            stars=get_int(payload, "stargazers_count"),
            open_issue_count=get_int(payload, "open_issues_count"),
            size_kb=get_int(payload, "size"),
            created_at=get_datetime(payload, "created_at"),
            pushed_at=get_datetime(payload, "pushed_at"),
            infrastructure=infrastructure,
        )

    def _detect_infrastructure(
        self, org: str, name: str, default_branch: str
    ) -> RepositoryInfrastructure:
        """Infer agent-readiness from the repository file tree.

        A truncated tree is fine: we only need presence signals, and the tree API
        returns the most significant entries first for large repositories.
        """
        tree_payload = self._client.get(
            f"/repos/{org}/{name}/git/trees/{default_branch}",
            {"recursive": "1"},
            allow_missing=True,
        )
        tree = dict(tree_payload) if isinstance(tree_payload, dict) else {}
        entries = objects(get_array(tree, "tree"))
        paths = [get_str(entry, "path") for entry in entries]
        if not paths:
            return RepositoryInfrastructure()

        blobs = [
            path
            for path, entry in zip(paths, entries, strict=True)
            if get_str(entry, "type") == "blob"
        ]
        test_files = [path for path in blobs if _is_test_path(path)]

        def has_any(candidates: Sequence[str]) -> bool:
            return any(path == c or path.startswith(f"{c}/") for path in paths for c in candidates)

        return RepositoryInfrastructure(
            has_ci=has_any(_CI_CONFIG_PATHS),
            has_tests=bool(test_files),
            has_lint_config=has_any(_LINT_CONFIG_FILES),
            has_type_checking=has_any(_TYPE_CONFIG_FILES),
            has_setup_docs=has_any(_SETUP_DOCS),
            has_dependency_manifest=has_any(_DEP_MANIFESTS),
            has_containerization=has_any(_CONTAINER_FILES),
            test_file_ratio=round(len(test_files) / len(blobs), 4) if blobs else 0.0,
        )

    # ------------------------------------------------------------------ pull requests
    def _collect_pull_requests(
        self, org: str, name: str, since: datetime
    ) -> tuple[list[PullRequest], bool]:
        ingest = self._settings.ingestion
        collected: list[PullRequest] = []
        truncated = False
        seen = 0
        for payload in self._client.paginate(
            f"/repos/{org}/{name}/pulls",
            {"state": "all", "sort": "updated", "direction": "desc"},
            max_items=ingest.max_pull_requests_per_repository * 2,
        ):
            created_at = get_datetime(payload, "created_at")
            if created_at is None:
                continue
            if created_at < since:
                # Sorted by update time, so older PRs may still follow; keep scanning
                # a bounded number before giving up.
                seen += 1
                if seen > 50:
                    break
                continue
            author_login = nested_str(payload, "user", "login")
            author_is_bot = (
                looks_like_bot(author_login) or nested_str(payload, "user", "type") == "Bot"
            )
            if author_is_bot and not ingest.include_bot_pull_requests:
                continue
            number = get_int(payload, "number")
            pull = self._collect_pull_request_detail(org, name, number, payload, author_is_bot)
            collected.append(pull)
            if len(collected) >= ingest.max_pull_requests_per_repository:
                truncated = True
                break
        return collected, truncated

    def _collect_pull_request_detail(
        self,
        org: str,
        name: str,
        number: int,
        list_payload: JSONObject,
        author_is_bot: bool,
    ) -> PullRequest:
        detail = self._client.get_object(f"/repos/{org}/{name}/pulls/{number}")
        payload = {**list_payload, **detail}

        files: tuple[PullRequestFile, ...] = ()
        if self._settings.ingestion.fetch_file_details:
            files = tuple(
                PullRequestFile(
                    path=get_str(item, "filename"),
                    additions=get_int(item, "additions"),
                    deletions=get_int(item, "deletions"),
                    status=get_str(item, "status", "modified"),
                )
                for item in self._client.paginate(
                    f"/repos/{org}/{name}/pulls/{number}/files", max_items=300
                )
            )

        commits = tuple(
            PullRequestCommit(
                sha=get_str(item, "sha"),
                author=nested_str(item, "author", "login")
                or nested_str(item, "commit", "author", "name"),
                committed_at=get_datetime(get_object(get_object(item, "commit"), "author"), "date")
                or get_datetime(payload, "created_at")
                or datetime.now(timezone.utc),
                message=nested_str(item, "commit", "message")[:400],
            )
            for item in self._client.paginate(
                f"/repos/{org}/{name}/pulls/{number}/commits", max_items=250
            )
        )

        reviews: list[Review] = []
        for item in self._client.paginate(
            f"/repos/{org}/{name}/pulls/{number}/reviews", max_items=100
        ):
            submitted = get_datetime(item, "submitted_at")
            if submitted is None:
                continue
            login = nested_str(item, "user", "login")
            reviews.append(
                Review(
                    id=str(get_int(item, "id")),
                    author=login,
                    state=_review_state(get_str(item, "state")),
                    submitted_at=submitted,
                    is_bot=looks_like_bot(login),
                )
            )

        comments: list[Comment] = []
        for item in self._client.paginate(
            f"/repos/{org}/{name}/issues/{number}/comments", max_items=100
        ):
            created = get_datetime(item, "created_at")
            if created is None:
                continue
            login = nested_str(item, "user", "login")
            comments.append(
                Comment(
                    id=str(get_int(item, "id")),
                    author=login,
                    created_at=created,
                    body_length=len(get_str(item, "body")),
                    is_bot=looks_like_bot(login),
                )
            )

        head_sha = nested_str(payload, "head", "sha")
        ci_status, ci_runs, first_attempt_passed = self._collect_ci(org, name, head_sha)
        title = get_str(payload, "title")
        body = get_str(payload, "body")

        first_review_at = min((r.submitted_at for r in reviews), default=None)
        return PullRequest(
            id=str(get_int(payload, "id")),
            repository=name,
            number=number,
            title=title,
            body=body[:4000],
            author=nested_str(payload, "user", "login"),
            author_is_bot=author_is_bot,
            labels=get_str_tuple(payload, "labels"),
            created_at=get_datetime(payload, "created_at") or datetime.now(timezone.utc),
            merged_at=get_datetime(payload, "merged_at"),
            closed_at=get_datetime(payload, "closed_at"),
            first_review_at=first_review_at,
            ci_status=ci_status,
            ci_run_count=ci_runs,
            ci_first_attempt_passed=first_attempt_passed,
            additions=get_int(payload, "additions"),
            deletions=get_int(payload, "deletions"),
            changed_files=files,
            commits=commits,
            reviews=tuple(reviews),
            comments=tuple(comments),
            linked_issue_number=_extract_linked_issue(f"{title}\n{body}"),
            was_reverted=False,
            reverts_pr_number=_extract_reverted_pr(title),
            source=SourceKind.GITHUB,
            url=get_str(payload, "html_url") or None,
        )

    def _collect_ci(
        self, org: str, name: str, head_sha: str
    ) -> tuple[CIStatus, int, bool | None]:
        """Read check runs for the head commit.

        ``ci_first_attempt_passed`` is only known when a check has exactly one run;
        otherwise it stays ``None`` rather than being guessed.
        """
        if not head_sha:
            return CIStatus.NONE, 0, None
        payload = self._client.get(
            f"/repos/{org}/{name}/commits/{head_sha}/check-runs",
            {"per_page": 100},
            allow_missing=True,
        )
        runs = objects(get_array(dict(payload) if isinstance(payload, dict) else {}, "check_runs"))
        if not runs:
            return CIStatus.NONE, 0, None
        conclusions = [get_str(run, "conclusion") for run in runs]
        failed = [c for c in conclusions if c in {"failure", "timed_out", "cancelled"}]
        attempts = max(get_int(run, "run_attempt", 1) for run in runs)
        status = CIStatus.FAILURE if failed else CIStatus.SUCCESS
        first_attempt_passed = status is CIStatus.SUCCESS and attempts <= 1
        return status, max(1, attempts), first_attempt_passed

    # ------------------------------------------------------------------ issues
    def _collect_issues(self, org: str, name: str, since: datetime) -> list[Issue]:
        limit = self._settings.ingestion.max_issues_per_repository
        if limit == 0:
            return []
        issues: list[Issue] = []
        for payload in self._client.paginate(
            f"/repos/{org}/{name}/issues",
            {"state": "all", "since": since.isoformat(), "sort": "created", "direction": "desc"},
            max_items=limit * 2,
        ):
            if "pull_request" in payload:  # GitHub returns PRs from the issues endpoint.
                continue
            created = get_datetime(payload, "created_at")
            if created is None or created < since:
                continue
            body = get_str(payload, "body")
            issues.append(
                Issue(
                    id=str(get_int(payload, "id")),
                    repository=name,
                    number=get_int(payload, "number"),
                    title=get_str(payload, "title"),
                    body=body[:4000],
                    author=nested_str(payload, "user", "login"),
                    labels=get_str_tuple(payload, "labels"),
                    created_at=created,
                    closed_at=get_datetime(payload, "closed_at"),
                    comment_count=get_int(payload, "comments"),
                )
            )
            if len(issues) >= limit:
                break
        return issues


def _review_state(raw: str) -> ReviewState:
    normalized = raw.upper()
    if normalized == "APPROVED":
        return ReviewState.APPROVED
    if normalized == "CHANGES_REQUESTED":
        return ReviewState.CHANGES_REQUESTED
    return ReviewState.COMMENTED


def _extract_linked_issue(text: str) -> int | None:
    """Find a ``Fixes #123`` style reference."""
    match = re.search(
        r"\b(?:fixes|closes|resolves|fix|close|resolve)\s+#(\d+)", text, re.IGNORECASE
    )
    return int(match.group(1)) if match else None


def _extract_reverted_pr(title: str) -> int | None:
    match = re.match(r'^revert\s+"?.*?#(\d+)', title.strip(), re.IGNORECASE)
    return int(match.group(1)) if match else None
