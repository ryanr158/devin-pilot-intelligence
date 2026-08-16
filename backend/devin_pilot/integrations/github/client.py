"""A production-minded GitHub REST client.

Handles the four things that break naive GitHub scripts: pagination, secondary
rate limits, transient 5xx/network errors, and repeated identical reads.
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from types import TracebackType

import httpx
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from devin_pilot.config import Settings, get_settings
from devin_pilot.errors import (
    AuthenticationError,
    NotFoundError,
    RateLimitExceededError,
    SourceError,
)
from devin_pilot.integrations.github.cache import ResponseCache
from devin_pilot.logging_config import get_logger
from devin_pilot.utils.json_tools import JSONObject, JSONValue, as_array, as_object

logger = get_logger(__name__)

_RETRYABLE_STATUS = frozenset({500, 502, 503, 504, 522})
_MAX_RATE_LIMIT_WAIT_SECONDS = 300.0


class TransientGitHubError(SourceError):
    """A retryable failure (5xx, timeout, connection reset)."""


class _RateLimiter:
    """Simple client-side throttle so we stay well under the abuse limits."""

    def __init__(self, requests_per_second: float) -> None:
        self._min_interval = 1.0 / requests_per_second if requests_per_second > 0 else 0.0
        self._last_request = 0.0

    def wait(self) -> None:
        if self._min_interval <= 0:
            return
        elapsed = time.monotonic() - self._last_request
        if elapsed < self._min_interval:
            time.sleep(self._min_interval - elapsed)
        self._last_request = time.monotonic()


class RateLimitStatus:
    """Snapshot of the rate-limit headers from the most recent response."""

    def __init__(self) -> None:
        self.limit: int | None = None
        self.remaining: int | None = None
        self.reset_at: float | None = None

    def update(self, headers: Mapping[str, str]) -> None:
        limit = headers.get("x-ratelimit-limit")
        remaining = headers.get("x-ratelimit-remaining")
        reset = headers.get("x-ratelimit-reset")
        if limit and limit.isdigit():
            self.limit = int(limit)
        if remaining and remaining.isdigit():
            self.remaining = int(remaining)
        if reset and reset.isdigit():
            self.reset_at = float(reset)

    @property
    def seconds_until_reset(self) -> float:
        if self.reset_at is None:
            return 0.0
        return max(0.0, self.reset_at - time.time())


class GitHubClient:
    """Thin, typed wrapper over the GitHub REST API."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
        cache: ResponseCache | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        token = (
            self._settings.github_token.get_secret_value()
            if self._settings.github_token is not None
            else None
        )
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "devin-pilot-intelligence/0.1",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=self._settings.github_api_url,
            headers=headers,
            timeout=self._settings.http_timeout_seconds,
            follow_redirects=True,
        )
        if client is not None:
            self._client.headers.update(headers)
        self._limiter = _RateLimiter(self._settings.github_requests_per_second)
        self._cache = cache or ResponseCache(
            self._settings.cache_dir / "github", self._settings.cache_ttl_seconds
        )
        self.rate_limit = RateLimitStatus()
        self.request_count = 0
        self.cache_hits = 0

    # ------------------------------------------------------------------ lifecycle
    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> GitHubClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def authenticated(self) -> bool:
        return "Authorization" in self._client.headers

    # ------------------------------------------------------------------ requests
    def _cache_key(self, path: str, params: Mapping[str, str | int] | None) -> str:
        rendered = "&".join(f"{k}={params[k]}" for k in sorted(params)) if params else ""
        return f"GET {path}?{rendered}"

    def get(
        self,
        path: str,
        params: Mapping[str, str | int] | None = None,
        *,
        use_cache: bool = True,
        allow_missing: bool = False,
    ) -> JSONValue:
        """GET one resource, with caching, throttling and retries."""
        key = self._cache_key(path, params)
        if use_cache:
            cached = self._cache.get(key)
            if cached is not None:
                self.cache_hits += 1
                return cached

        try:
            payload = self._request_with_retry(path, params)
        except NotFoundError:
            if allow_missing:
                return None
            raise

        if use_cache:
            self._cache.set(key, payload)
        return payload

    def _request_with_retry(
        self, path: str, params: Mapping[str, str | int] | None
    ) -> JSONValue:
        def _log_retry(state: RetryCallState) -> None:
            logger.warning(
                "Retrying GitHub GET %s (attempt %s): %s",
                path,
                state.attempt_number,
                state.outcome.exception() if state.outcome else "unknown",
            )

        retrying = Retrying(
            stop=stop_after_attempt(self._settings.github_max_retries + 1),
            wait=wait_exponential_jitter(initial=1.0, max=20.0),
            retry=retry_if_exception_type((TransientGitHubError, httpx.TransportError)),
            before_sleep=_log_retry,
            reraise=True,
        )
        for attempt in retrying:
            with attempt:
                return self._request_once(path, params)
        raise SourceError(f"GitHub GET {path} exhausted retries")  # pragma: no cover

    def _request_once(
        self, path: str, params: Mapping[str, str | int] | None
    ) -> JSONValue:
        self._limiter.wait()
        self.request_count += 1
        try:
            response = self._client.get(path, params=dict(params or {}))
        except httpx.TimeoutException as exc:
            raise TransientGitHubError(f"Timeout calling GitHub {path}") from exc

        self.rate_limit.update(response.headers)

        if response.status_code in _RETRYABLE_STATUS:
            raise TransientGitHubError(
                f"GitHub returned {response.status_code} for {path}"
            )
        if response.status_code in (401, 403):
            self._handle_forbidden(response, path)
        if response.status_code == 404:
            raise NotFoundError(f"GitHub resource not found: {path}")
        if response.status_code >= 400:
            raise SourceError(
                f"GitHub GET {path} failed with {response.status_code}: {response.text[:200]}"
            )
        if not response.content:
            return None
        parsed: JSONValue = response.json()
        return parsed

    def _handle_forbidden(self, response: httpx.Response, path: str) -> None:
        """Distinguish auth failures from rate limiting, and wait when sensible."""
        remaining = response.headers.get("x-ratelimit-remaining")
        retry_after = response.headers.get("retry-after")
        body = response.text.lower()

        is_rate_limited = remaining == "0" or "rate limit" in body or retry_after is not None
        if response.status_code == 401 or not is_rate_limited:
            if not self.authenticated:
                raise AuthenticationError(
                    "GitHub rejected an unauthenticated request. Set GITHUB_TOKEN, or use "
                    "demo mode (`devin-pilot demo`) to explore without credentials."
                )
            raise AuthenticationError(
                f"GitHub rejected the request to {path}. The token may be expired or "
                "missing the 'repo'/'read:org' scopes."
            )

        wait_seconds = (
            float(retry_after)
            if retry_after is not None and retry_after.isdigit()
            else self.rate_limit.seconds_until_reset
        )
        if wait_seconds <= 0 or wait_seconds > _MAX_RATE_LIMIT_WAIT_SECONDS:
            raise RateLimitExceededError(
                f"GitHub rate limit exhausted; resets in {wait_seconds:.0f}s",
                retry_after_seconds=wait_seconds,
            )
        logger.warning("GitHub rate limited; sleeping %.0fs before retry", wait_seconds + 1)
        time.sleep(wait_seconds + 1)
        raise TransientGitHubError("Rate limited, retrying after reset")

    # ------------------------------------------------------------------ helpers
    def get_object(self, path: str, params: Mapping[str, str | int] | None = None) -> JSONObject:
        return as_object(self.get(path, params))

    def paginate(
        self,
        path: str,
        params: Mapping[str, str | int] | None = None,
        *,
        per_page: int = 100,
        max_items: int | None = None,
    ) -> Iterator[JSONObject]:
        """Yield items across pages, honouring ``max_items``.

        Works for both list endpoints and search endpoints (``{"items": [...]}``).
        """
        page = 1
        yielded = 0
        while True:
            page_params: dict[str, str | int] = dict(params or {})
            page_params.update({"per_page": min(per_page, 100), "page": page})
            payload = self.get(path, page_params)
            if isinstance(payload, dict):
                items = as_array(payload.get("items"))
            else:
                items = as_array(payload)
            if not items:
                return
            for item in items:
                if isinstance(item, dict):
                    yield item
                    yielded += 1
                    if max_items is not None and yielded >= max_items:
                        return
            if len(items) < min(per_page, 100):
                return
            page += 1
            if page > 100:  # GitHub hard-caps pagination depth on most endpoints.
                logger.info("Stopping pagination of %s at page limit", path)
                return
