"""A small on-disk response cache for GitHub reads.

Analysis runs re-read the same pull requests often (re-running scoring while
iterating on the model), and the GitHub REST rate limit is the binding constraint.
The cache is content-addressed by method+url+params and expires by TTL.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from devin_pilot.logging_config import get_logger

logger = get_logger(__name__)

JSONValue = str | int | float | bool | None | list["JSONValue"] | dict[str, "JSONValue"]


class ResponseCache:
    """TTL cache storing JSON payloads as files under ``root``."""

    def __init__(self, root: Path, ttl_seconds: int) -> None:
        self._root = root
        self._ttl = ttl_seconds
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def enabled(self) -> bool:
        return self._ttl > 0

    def _path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self._root / f"{digest}.json"

    def get(self, key: str) -> JSONValue | None:
        if not self.enabled:
            return None
        path = self._path(key)
        if not path.exists():
            return None
        if time.time() - path.stat().st_mtime > self._ttl:
            return None
        try:
            with path.open("r", encoding="utf-8") as handle:
                payload: JSONValue = json.load(handle)
        except (OSError, json.JSONDecodeError):
            logger.debug("Discarding unreadable cache entry %s", path)
            return None
        return payload

    def set(self, key: str, value: JSONValue) -> None:
        if not self.enabled:
            return
        path = self._path(key)
        tmp = path.with_suffix(".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as handle:
                json.dump(value, handle)
            tmp.replace(path)
        except OSError as exc:  # pragma: no cover - disk issues
            logger.warning("Could not write cache entry %s: %s", path, exc)

    def clear(self) -> int:
        removed = 0
        for path in self._root.glob("*.json"):
            try:
                path.unlink()
                removed += 1
            except OSError:  # pragma: no cover
                continue
        return removed
