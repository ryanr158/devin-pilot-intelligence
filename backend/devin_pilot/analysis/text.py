"""Text normalization used for task similarity and pattern naming.

Raw PR titles are noisy in ways that hurt clustering: version numbers, ticket ids,
SHAs and per-instance identifiers make two instances of the same recurring task look
different. Normalizing them to placeholder tokens is what lets
``Bump lodash from 4.17.20 to 4.17.21`` and ``Bump axios from 1.2.0 to 1.3.0`` land
in the same cluster while still keeping the shape of the work.
"""

from __future__ import annotations

import re

_VERSION = re.compile(r"\bv?\d+\.\d+(?:\.\d+)*(?:-[0-9a-z.]+)?\b", re.IGNORECASE)
_SHA = re.compile(r"\b[0-9a-f]{7,40}\b", re.IGNORECASE)
_TICKET = re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d+\b")
_ISSUE_REF = re.compile(r"#\d+")
_NUMBER = re.compile(r"\b\d+\b")
_URL = re.compile(r"https?://\S+")
_CODE_BLOCK = re.compile(r"```.*?```", re.DOTALL)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_CHECKLIST = re.compile(r"^\s*[-*]\s*\[[ xX]\]\s*", re.MULTILINE)
_WHITESPACE = re.compile(r"\s+")
_CONVENTIONAL_PREFIX = re.compile(
    r"^(feat|fix|chore|docs|refactor|test|ci|build|perf|style|revert)(\([^)]*\))?!?:\s*",
    re.IGNORECASE,
)

STOPWORDS = frozenset(
    (
        # fmt: off
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
        "in", "into", "is", "it", "its", "of", "on", "or", "that", "the", "to", "with",
        "we", "this", "these", "those", "you", "your", "our", "not", "but", "if",
        "then", "than", "so", "such", "use", "used", "using",
        "add", "adds", "added", "update", "updates", "updated", "fix", "fixes", "fixed",
        "make", "makes", "made", "new", "also", "should", "would", "could", "can",
        "will", "just", "very", "more", "most", "some", "any", "all", "other",
        "pr", "issue", "please", "review", "merge", "branch", "main", "master",
        "version",
        # fmt: on
    )
)


def normalize_title(title: str) -> str:
    """Normalize a PR title for similarity comparison."""
    text = _CONVENTIONAL_PREFIX.sub("", title.strip())
    text = _URL.sub(" ", text)
    text = _TICKET.sub(" <ticket> ", text)
    text = _ISSUE_REF.sub(" <ref> ", text)
    text = _VERSION.sub(" <version> ", text)
    text = _SHA.sub(" <sha> ", text)
    text = _NUMBER.sub(" <num> ", text)
    text = re.sub(r"[^\w<>/.\-\s]", " ", text)
    return _WHITESPACE.sub(" ", text).strip().lower()


def normalize_body(body: str, max_chars: int = 600) -> str:
    """Strip templates/boilerplate from a PR body and truncate it."""
    text = _HTML_COMMENT.sub(" ", body)
    text = _CODE_BLOCK.sub(" ", text)
    text = _CHECKLIST.sub(" ", text)
    text = _URL.sub(" ", text)
    text = _VERSION.sub(" <version> ", text)
    text = _SHA.sub(" <sha> ", text)
    text = re.sub(r"[^\w<>/.\-\s]", " ", text)
    text = _WHITESPACE.sub(" ", text).strip().lower()
    return text[:max_chars]


def path_tokens(paths: tuple[str, ...], max_tokens: int = 24) -> str:
    """Turn changed file paths into similarity tokens.

    Two tasks that touch the same directories and file types are usually the same
    kind of work, so path structure is a strong (and cheap) similarity signal.
    """
    tokens: list[str] = []
    for path in paths:
        parts = [part for part in path.split("/") if part]
        for part in parts[:-1]:
            tokens.append(f"dir_{part.lower()}")
        if parts:
            leaf = parts[-1]
            if "." in leaf:
                tokens.append(f"ext_{leaf.rsplit('.', 1)[1].lower()}")
            tokens.append(f"file_{leaf.split('.')[0].lower()}")
    unique: list[str] = []
    for token in tokens:
        if token not in unique:
            unique.append(token)
        if len(unique) >= max_tokens:
            break
    return " ".join(unique)


def build_task_text(title: str, body: str, paths: tuple[str, ...], labels: tuple[str, ...]) -> str:
    """Compose the document used for TF-IDF similarity between tasks."""
    label_tokens = " ".join(f"label_{label.lower().replace(' ', '_')}" for label in labels)
    return " ".join(
        part
        for part in (
            normalize_title(title),
            normalize_title(title),  # title carries the most signal; weight it twice
            normalize_body(body, 400),
            path_tokens(paths),
            label_tokens,
        )
        if part
    )


def keywords(texts: list[str], limit: int = 6) -> tuple[str, ...]:
    """Most frequent meaningful tokens across a group of task texts."""
    counts: dict[str, int] = {}
    for text in texts:
        seen: set[str] = set()
        for token in text.split():
            if (
                len(token) < 3
                or token in STOPWORDS
                or token.startswith(("<", "dir_", "ext_", "file_", "label_"))
            ):
                continue
            if token in seen:
                continue
            seen.add(token)
            counts[token] = counts.get(token, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return tuple(token for token, _ in ordered[:limit])


def title_shape(title: str) -> str:
    """A coarse shape of the title, used to name discovered patterns."""
    normalized = normalize_title(title)
    words = [word for word in normalized.split() if word not in STOPWORDS]
    return " ".join(words[:5])
