"""Collector mapping: GitHub REST payloads -> normalized SourceDataset."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from devin_pilot.config import IngestionSettings, Settings
from devin_pilot.errors import NotFoundError
from devin_pilot.integrations.github.cache import ResponseCache
from devin_pilot.integrations.github.client import GitHubClient
from devin_pilot.integrations.github.collector import GitHubCollector, looks_like_bot
from devin_pilot.models.source import CIStatus, ReviewState, SourceKind

RECENT = datetime.now(timezone.utc) - timedelta(days=10)
STALE = datetime.now(timezone.utc) - timedelta(days=900)


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def repo_payload(name: str, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": 1,
        "name": name,
        "full_name": f"acme/{name}",
        "description": "Service",
        "language": "Python",
        "topics": ["backend"],
        "default_branch": "main",
        "archived": False,
        "fork": False,
        "stargazers_count": 12,
        "open_issues_count": 3,
        "size": 4096,
        "created_at": iso(STALE),
        "pushed_at": iso(RECENT),
    }
    payload.update(overrides)
    return payload


def pr_payload(number: int, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": 1000 + number,
        "number": number,
        "title": f"chore(deps): bump lodash in api #{number}",
        "body": "Routine upgrade. Fixes #42",
        "user": {"login": "alice", "type": "User"},
        "labels": [{"name": "dependencies"}],
        "created_at": iso(RECENT),
        "merged_at": iso(RECENT + timedelta(hours=5)),
        "closed_at": iso(RECENT + timedelta(hours=5)),
        "additions": 4,
        "deletions": 2,
        "head": {"sha": "headsha"},
        "html_url": f"https://github.com/acme/api/pull/{number}",
    }
    payload.update(overrides)
    return payload


class FakeGitHub:
    """A minimal in-memory GitHub, routing only the endpoints the collector uses."""

    def __init__(
        self,
        *,
        repos: list[dict[str, object]] | None = None,
        pulls: list[dict[str, object]] | None = None,
        issues: list[dict[str, object]] | None = None,
        tree: list[dict[str, object]] | None = None,
        check_runs: list[dict[str, object]] | None = None,
        reviews: list[dict[str, object]] | None = None,
        comments: list[dict[str, object]] | None = None,
        commits: list[dict[str, object]] | None = None,
        org_missing: bool = False,
    ) -> None:
        self.repos = repos if repos is not None else [repo_payload("api")]
        self.pulls = pulls if pulls is not None else [pr_payload(7)]
        self.issues = issues or []
        self.tree = (
            tree
            if tree is not None
            else [
                {"path": ".github/workflows", "type": "tree"},
                {"path": ".github/workflows/ci.yml", "type": "blob"},
                {"path": "pyproject.toml", "type": "blob"},
                {"path": "README.md", "type": "blob"},
                {"path": "tests/test_api.py", "type": "blob"},
                {"path": "app/main.py", "type": "blob"},
            ]
        )
        self.check_runs = (
            check_runs
            if check_runs is not None
            else [{"conclusion": "success", "run_attempt": 1}]
        )
        self.reviews = (
            reviews
            if reviews is not None
            else [
                {
                    "id": 501,
                    "user": {"login": "bob"},
                    "state": "APPROVED",
                    "submitted_at": iso(RECENT + timedelta(hours=2)),
                }
            ]
        )
        self.comments = (
            comments
            if comments is not None
            else [
                {
                    "id": 601,
                    "user": {"login": "dependabot[bot]"},
                    "created_at": iso(RECENT + timedelta(hours=1)),
                    "body": "looks good",
                }
            ]
        )
        self.commits = (
            commits
            if commits is not None
            else [
                {
                    "sha": "c1",
                    "author": {"login": "alice"},
                    "commit": {
                        "message": "bump lodash",
                        "author": {"name": "Alice", "date": iso(RECENT)},
                    },
                }
            ]
        )
        self.org_missing = org_missing
        self.paths: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.paths.append(path)
        page = int(request.url.params.get("page", 1))

        def listing(items: list[dict[str, object]]) -> httpx.Response:
            return httpx.Response(200, json=items if page == 1 else [])

        if path == "/orgs/acme/repos":
            if self.org_missing:
                return httpx.Response(404, text="Not Found")
            return listing(self.repos)
        if path == "/users/acme/repos":
            return listing(self.repos)
        if match := re.fullmatch(r"/repos/acme/([^/]+)", path):
            known = next((r for r in self.repos if r["name"] == match.group(1)), None)
            if known is None:
                return httpx.Response(404, text="Not Found")
            return httpx.Response(200, json=known)
        if re.fullmatch(r"/repos/acme/[^/]+/git/trees/main", path):
            return httpx.Response(200, json={"tree": self.tree})
        if re.fullmatch(r"/repos/acme/[^/]+/pulls", path):
            return listing(self.pulls)
        if match := re.fullmatch(r"/repos/acme/[^/]+/pulls/(\d+)", path):
            number = int(match.group(1))
            found = next(p for p in self.pulls if p["number"] == number)
            return httpx.Response(200, json=found)
        if re.fullmatch(r"/repos/acme/[^/]+/pulls/\d+/files", path):
            return listing(
                [
                    {
                        "filename": "services/api/package.json",
                        "additions": 2,
                        "deletions": 2,
                        "status": "modified",
                    },
                    {
                        "filename": "tests/test_api.py",
                        "additions": 2,
                        "deletions": 0,
                        "status": "modified",
                    },
                ]
            )
        if re.fullmatch(r"/repos/acme/[^/]+/pulls/\d+/commits", path):
            return listing(self.commits)
        if re.fullmatch(r"/repos/acme/[^/]+/pulls/\d+/reviews", path):
            return listing(self.reviews)
        if re.fullmatch(r"/repos/acme/[^/]+/issues/\d+/comments", path):
            return listing(self.comments)
        if re.fullmatch(r"/repos/acme/[^/]+/issues", path):
            return listing(self.issues)
        if re.fullmatch(r"/repos/acme/[^/]+/commits/[^/]+/check-runs", path):
            return httpx.Response(200, json={"check_runs": self.check_runs})
        return httpx.Response(404, text=f"unhandled {path}")


def build_collector(
    api: FakeGitHub, tmp_path: Path, ingestion: IngestionSettings | None = None
) -> GitHubCollector:
    settings = Settings(
        database_url="sqlite://",
        github_token="test-token",
        github_requests_per_second=50,
        cache_dir=tmp_path / "cache",
        ingestion=ingestion or IngestionSettings(),
    )
    client = GitHubClient(
        settings=settings,
        client=httpx.Client(
            base_url=settings.github_api_url, transport=httpx.MockTransport(api), timeout=5.0
        ),
        cache=ResponseCache(tmp_path / "cache" / "github", ttl_seconds=60),
    )
    return GitHubCollector(client=client, settings=settings)


def test_bot_detection() -> None:
    assert looks_like_bot("dependabot[bot]") is True
    assert looks_like_bot("Renovate") is True
    assert looks_like_bot("release-bot") is True
    assert looks_like_bot("alice") is False


def test_repository_listing_skips_forks_and_archives(tmp_path: Path) -> None:
    api = FakeGitHub(
        repos=[
            repo_payload("api"),
            repo_payload("old", archived=True),
            repo_payload("mirror", fork=True),
        ]
    )
    collector = build_collector(api, tmp_path)

    assert list(collector.list_repositories("acme")) == ["api"]


def test_repository_listing_falls_back_to_a_user_account(tmp_path: Path) -> None:
    api = FakeGitHub(org_missing=True)
    collector = build_collector(api, tmp_path)

    assert list(collector.list_repositories("acme")) == ["api"]
    assert "/users/acme/repos" in api.paths


def test_invisible_organization_gets_an_actionable_error(tmp_path: Path) -> None:
    api = FakeGitHub(repos=[])
    collector = build_collector(api, tmp_path)

    with pytest.raises(NotFoundError, match="token has access"):
        collector.list_repositories("acme")


def test_collect_maps_payloads_into_the_analysis_input(tmp_path: Path) -> None:
    api = FakeGitHub(
        issues=[
            {
                "id": 900,
                "number": 42,
                "title": "Upgrade lodash",
                "body": "It is behind.",
                "user": {"login": "carol"},
                "labels": [{"name": "chore"}],
                "created_at": iso(RECENT - timedelta(days=1)),
                "closed_at": iso(RECENT),
                "comments": 2,
            },
            {"id": 901, "number": 43, "pull_request": {"url": "x"}},
        ]
    )
    dataset = build_collector(api, tmp_path).collect("acme", ["api"])

    assert dataset.source is SourceKind.GITHUB
    assert dataset.organization == "acme"
    assert [issue.number for issue in dataset.issues] == [42]

    repo = dataset.repositories[0]
    assert repo.full_name == "acme/api"
    assert repo.primary_language == "Python"
    assert repo.infrastructure.has_ci is True
    assert repo.infrastructure.has_tests is True
    assert repo.infrastructure.has_dependency_manifest is True
    assert repo.infrastructure.has_setup_docs is True
    assert 0.0 < repo.infrastructure.test_file_ratio <= 1.0

    pull = dataset.pull_requests[0]
    assert pull.number == 7
    assert pull.repository == "api"
    assert pull.labels == ("dependencies",)
    assert pull.linked_issue_number == 42
    assert pull.ci_status is CIStatus.SUCCESS
    assert pull.ci_first_attempt_passed is True
    assert [file.path for file in pull.changed_files] == [
        "services/api/package.json",
        "tests/test_api.py",
    ]
    assert pull.commits[0].author == "alice"
    assert pull.reviews[0].state is ReviewState.APPROVED
    assert pull.first_review_at == pull.reviews[0].submitted_at
    assert pull.comments[0].is_bot is True
    assert {contributor.login for contributor in dataset.contributors} == {"alice", "bob"}
    assert any("GitHub requests" in note for note in dataset.notes)


def test_reverts_and_stale_pull_requests_are_handled(tmp_path: Path) -> None:
    api = FakeGitHub(
        pulls=[
            pr_payload(9, title='Revert "fix(api): retry timeouts (#8)"', body="rollback"),
            pr_payload(2, created_at=iso(STALE), merged_at=iso(STALE)),
        ]
    )
    dataset = build_collector(api, tmp_path).collect("acme", ["api"])

    assert [pull.number for pull in dataset.pull_requests] == [9]
    assert dataset.pull_requests[0].reverts_pr_number == 8
    assert dataset.pull_requests[0].linked_issue_number is None


def test_bot_pull_requests_are_kept_and_flagged_by_default(tmp_path: Path) -> None:
    """Dependabot activity is evidence about a class of work, so it is kept, not hidden."""
    api = FakeGitHub(
        pulls=[pr_payload(11, user={"login": "dependabot[bot]", "type": "Bot"})]
    )
    dataset = build_collector(api, tmp_path).collect("acme", ["api"])

    assert dataset.pull_requests[0].author_is_bot is True
    bot_contributors = {c.login for c in dataset.contributors if c.is_bot}
    assert "dependabot[bot]" in bot_contributors


def test_bot_pull_requests_can_be_excluded(tmp_path: Path) -> None:
    api = FakeGitHub(
        pulls=[pr_payload(11, user={"login": "dependabot[bot]", "type": "Bot"})]
    )
    collector = build_collector(
        api, tmp_path, IngestionSettings(include_bot_pull_requests=False)
    )

    assert collector.collect("acme", ["api"]).pull_requests == ()


def test_failing_ci_and_reruns_are_reported_honestly(tmp_path: Path) -> None:
    api = FakeGitHub(
        check_runs=[
            {"conclusion": "failure", "run_attempt": 2},
            {"conclusion": "success", "run_attempt": 2},
        ]
    )
    pull = build_collector(api, tmp_path).collect("acme", ["api"]).pull_requests[0]

    assert pull.ci_status is CIStatus.FAILURE
    assert pull.ci_run_count == 2
    assert pull.ci_first_attempt_passed is False


def test_missing_ci_is_not_guessed(tmp_path: Path) -> None:
    api = FakeGitHub(check_runs=[])
    pull = build_collector(api, tmp_path).collect("acme", ["api"]).pull_requests[0]

    assert pull.ci_status is CIStatus.NONE
    assert pull.ci_first_attempt_passed is None


def test_inaccessible_repositories_are_noted_not_fatal(tmp_path: Path) -> None:
    api = FakeGitHub()
    dataset = build_collector(api, tmp_path).collect("acme", ["api", "secret-repo"])

    assert [repo.name for repo in dataset.repositories] == ["api"]
    assert any("Skipped secret-repo" in note for note in dataset.notes)


def test_progress_is_reported_per_repository(tmp_path: Path) -> None:
    seen: list[tuple[str, float]] = []
    build_collector(FakeGitHub(), tmp_path).collect(
        "acme", ["api"], progress=lambda message, fraction: seen.append((message, fraction))
    )

    assert seen[0] == ("Collecting acme/api", 0.0)
    assert seen[-1] == ("Collection complete", 1.0)
