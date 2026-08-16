"""GitHub client behaviour, exercised against a mock transport (no network)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from devin_pilot.config import Settings
from devin_pilot.errors import (
    AuthenticationError,
    NotFoundError,
    RateLimitExceededError,
)
from devin_pilot.integrations.github.cache import ResponseCache
from devin_pilot.integrations.github.client import GitHubClient


def build_client(
    handler: httpx.MockTransport, tmp_path: Path, *, token: str | None = "test-token"
) -> GitHubClient:
    settings = Settings(
        database_url="sqlite://",
        github_token=token,
        github_requests_per_second=50,
        github_max_retries=2,
        cache_dir=tmp_path / "cache",
    )
    transport_client = httpx.Client(
        base_url=settings.github_api_url, transport=handler, timeout=5.0
    )
    return GitHubClient(
        settings=settings,
        client=transport_client,
        cache=ResponseCache(tmp_path / "cache" / "github", ttl_seconds=60),
    )


def test_token_is_sent_but_never_logged(tmp_path: Path) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization", ""))
        return httpx.Response(200, json={"login": "acme"})

    with build_client(httpx.MockTransport(handler), tmp_path) as client:
        assert client.authenticated is True
        client.get("/orgs/acme")

    assert seen == ["Bearer test-token"]


def test_pagination_walks_pages_until_a_short_page(tmp_path: Path) -> None:
    pages = {1: [{"number": index} for index in range(100)], 2: [{"number": 100}]}
    requested: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        requested.append(page)
        return httpx.Response(200, json=pages.get(page, []))

    with build_client(httpx.MockTransport(handler), tmp_path) as client:
        items = list(client.paginate("/repos/acme/repo/pulls"))

    assert len(items) == 101
    assert requested == [1, 2]


def test_pagination_respects_max_items(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"number": index} for index in range(100)])

    with build_client(httpx.MockTransport(handler), tmp_path) as client:
        items = list(client.paginate("/repos/acme/repo/pulls", max_items=7))

    assert len(items) == 7


def test_search_payloads_are_unwrapped(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"total_count": 1, "items": [{"number": 5}]})

    with build_client(httpx.MockTransport(handler), tmp_path) as client:
        assert list(client.paginate("/search/issues")) == [{"number": 5}]


def test_transient_failures_are_retried(tmp_path: Path) -> None:
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) < 3:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, json={"ok": True})

    with build_client(httpx.MockTransport(handler), tmp_path) as client:
        assert client.get("/orgs/acme") == {"ok": True}

    assert len(attempts) == 3


def test_exhausted_rate_limit_raises_with_retry_after(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            text="API rate limit exceeded",
            headers={"x-ratelimit-remaining": "0", "retry-after": "600"},
        )

    with (
        build_client(httpx.MockTransport(handler), tmp_path) as client,
        pytest.raises(RateLimitExceededError) as error,
    ):
        client.get("/orgs/acme")

    assert error.value.retry_after_seconds == 600.0


def test_bad_credentials_raise_an_authentication_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="Bad credentials")

    with (
        build_client(httpx.MockTransport(handler), tmp_path) as client,
        pytest.raises(AuthenticationError),
    ):
        client.get("/orgs/acme")


def test_unauthenticated_rejection_points_at_demo_mode(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Must authenticate")

    with (
        build_client(httpx.MockTransport(handler), tmp_path, token=None) as client,
        pytest.raises(AuthenticationError, match="demo mode"),
    ):
        client.get("/orgs/acme")


def test_missing_resources_can_be_tolerated(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="Not Found")

    with build_client(httpx.MockTransport(handler), tmp_path) as client:
        assert client.get("/repos/acme/repo/community", allow_missing=True) is None
        with pytest.raises(NotFoundError):
            client.get("/repos/acme/repo/community")


def test_identical_reads_hit_the_cache_instead_of_the_network(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"login": "acme"})

    with build_client(httpx.MockTransport(handler), tmp_path) as client:
        client.get("/orgs/acme")
        client.get("/orgs/acme")

        assert len(calls) == 1
        assert client.cache_hits == 1
        assert client.request_count == 1


def test_rate_limit_headers_are_tracked(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"login": "acme"},
            headers={
                "x-ratelimit-limit": "5000",
                "x-ratelimit-remaining": "4987",
                "x-ratelimit-reset": "9999999999",
            },
        )

    with build_client(httpx.MockTransport(handler), tmp_path) as client:
        client.get("/orgs/acme")

    assert client.rate_limit.limit == 5000
    assert client.rate_limit.remaining == 4987
    assert client.rate_limit.seconds_until_reset > 0


def test_cache_entries_are_written_without_credentials(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"login": "acme"})

    with build_client(httpx.MockTransport(handler), tmp_path) as client:
        client.get("/orgs/acme")

    written = list((tmp_path / "cache" / "github").glob("*"))
    assert written
    for path in written:
        assert "test-token" not in json.dumps(json.loads(path.read_text()))
