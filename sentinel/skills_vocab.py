"""Shared skill vocabulary and alias normalisation (improvement spec 3.4).

Used by the generator tags (the first seven canonical tags), the resume claim
check and the verifier-facing labels. Names are normalised deterministically:
lower-case, trimmed, whitespace collapsed, then mapped through aliases to one
canonical hyphenated tag. Unknown names normalise to ``None`` so the claim
check can report them neutrally as "not covered by Sentinel's logs".
"""

from __future__ import annotations

import re
from typing import Final

_WHITESPACE_RE = re.compile(r"[\s_]+")

# The generator's v1 skill pool, in its original order (kept first so seeded
# synthetic batches stay byte-identical to the D1-D6 output).
GENERATOR_SKILLS: Final[tuple[str, ...]] = (
    "python",
    "data-cleaning",
    "sql",
    "pandas",
    "visualization",
    "statistics",
    "web-scraping",
)

CANONICAL_SKILLS: Final[tuple[str, ...]] = (
    *GENERATOR_SKILLS,
    "javascript",
    "machine-learning",
    "deep-learning",
    "excel",
    "java",
    "cpp",
    "csharp",
    "typescript",
    "git",
    "html",
    "css",
    "react",
    "cloud",
)

ALIASES: Final[dict[str, str]] = {
    # python
    "py": "python",
    "python3": "python",
    "python 3": "python",
    # data-cleaning
    "data cleaning": "data-cleaning",
    "datacleaning": "data-cleaning",
    "data wrangling": "data-cleaning",
    # sql
    "postgres": "sql",
    "postgresql": "sql",
    "mysql": "sql",
    "sqlite": "sql",
    "ms sql": "sql",
    "mssql": "sql",
    # visualization
    "visualisation": "visualization",
    "data visualization": "visualization",
    "data visualisation": "visualization",
    "viz": "visualization",
    # statistics
    "stats": "statistics",
    "statistical analysis": "statistics",
    # web-scraping
    "web scraping": "web-scraping",
    "webscraping": "web-scraping",
    "scraping": "web-scraping",
    # javascript
    "js": "javascript",
    "node": "javascript",
    "nodejs": "javascript",
    "node.js": "javascript",
    "ecmascript": "javascript",
    # machine-learning
    "ml": "machine-learning",
    "machine learning": "machine-learning",
    # deep-learning
    "dl": "deep-learning",
    "deep learning": "deep-learning",
    # excel
    "ms excel": "excel",
    "microsoft excel": "excel",
    # c++
    "c++": "cpp",
    # c#
    "c#": "csharp",
    # typescript
    "ts": "typescript",
    # git
    "github": "git",
    "version control": "git",
    # cloud
    "cloud computing": "cloud",
    "aws": "cloud",
    "gcp": "cloud",
    "azure": "cloud",
}

_CANONICAL_SET: Final[frozenset[str]] = frozenset(CANONICAL_SKILLS)


def _clean(name: str) -> str:
    return _WHITESPACE_RE.sub(" ", name.strip().lower())


_ALIAS_LOOKUP: Final[dict[str, str]] = {
    _clean(alias): tag for alias, tag in ALIASES.items()
}
for _tag in CANONICAL_SKILLS:
    _ALIAS_LOOKUP.setdefault(_clean(_tag), _tag)


def normalise(name: str) -> str | None:
    """Return the canonical tag for a claimed skill name, or None if unknown."""
    if not isinstance(name, str):
        return None
    cleaned = _clean(name)
    if not cleaned:
        return None
    return _ALIAS_LOOKUP.get(cleaned)


def is_canonical(name: str) -> bool:
    """True when `name` is already an exact canonical vocabulary tag."""
    return name in _CANONICAL_SET


__all__ = [
    "ALIASES",
    "CANONICAL_SKILLS",
    "GENERATOR_SKILLS",
    "is_canonical",
    "normalise",
]
