"""Typed accessors for untrusted JSON payloads.

API payloads are untyped and occasionally surprising (nulls where objects are
documented, strings where numbers are documented). These helpers keep the
integration code free of defensive clutter while staying strictly typed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone

JSONValue = str | int | float | bool | None | list["JSONValue"] | dict[str, "JSONValue"]
JSONObject = dict[str, JSONValue]


def as_object(value: JSONValue) -> JSONObject:
    """Return ``value`` as a JSON object, or an empty object."""
    if isinstance(value, dict):
        return value
    return {}


def as_array(value: JSONValue) -> list[JSONValue]:
    """Return ``value`` as a JSON array, or an empty list."""
    if isinstance(value, list):
        return value
    return []


def get_object(payload: Mapping[str, JSONValue], key: str) -> JSONObject:
    return as_object(payload.get(key))


def get_array(payload: Mapping[str, JSONValue], key: str) -> list[JSONValue]:
    return as_array(payload.get(key))


def get_str(payload: Mapping[str, JSONValue], key: str, default: str = "") -> str:
    value = payload.get(key)
    if isinstance(value, str):
        return value
    return default


def get_optional_str(payload: Mapping[str, JSONValue], key: str) -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) else None


def get_int(payload: Mapping[str, JSONValue], key: str, default: int = 0) -> int:
    value = payload.get(key)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


def get_float(payload: Mapping[str, JSONValue], key: str, default: float = 0.0) -> float:
    value = payload.get(key)
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def get_bool(payload: Mapping[str, JSONValue], key: str, default: bool = False) -> bool:
    value = payload.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in {"true", "1", "yes"}
    return default


def get_str_tuple(payload: Mapping[str, JSONValue], key: str) -> tuple[str, ...]:
    """Read a list of strings, or a list of ``{"name": ...}`` objects (GitHub labels)."""
    items: list[str] = []
    for entry in get_array(payload, key):
        if isinstance(entry, str):
            items.append(entry)
        elif isinstance(entry, dict):
            name = entry.get("name")
            if isinstance(name, str):
                items.append(name)
    return tuple(items)


def parse_datetime(value: JSONValue) -> datetime | None:
    """Parse an ISO-8601 timestamp (GitHub uses ``...Z``) into an aware datetime."""
    if not isinstance(value, str) or not value:
        return None
    text = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def get_datetime(payload: Mapping[str, JSONValue], key: str) -> datetime | None:
    return parse_datetime(payload.get(key))


def nested_str(payload: Mapping[str, JSONValue], *path: str) -> str:
    """Read ``payload[a][b][c]`` as a string, tolerating missing/None levels."""
    current: JSONValue = dict(payload)
    for key in path:
        current = as_object(current).get(key)
    return current if isinstance(current, str) else ""


def objects(values: Sequence[JSONValue]) -> list[JSONObject]:
    """Filter a JSON array down to its object entries."""
    return [value for value in values if isinstance(value, dict)]
