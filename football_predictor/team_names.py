"""
Canonical club names.

football-data.org and the preserved Bundesliga snapshot spell some clubs
differently. Ratings are stored under one canonical name, so every lookup —
building the snapshot, serving fixtures, serving a prediction — goes through
`canonical()` first. Without this, a club is looked up under a name it was
never stored with and silently falls back to the 1500 default.

Display always keeps the upstream name; only the lookup key is canonicalised.
"""

from __future__ import annotations

# football-data.org spelling -> canonical spelling used in the ratings.
ALIASES: dict[str, str] = {
    "TSG 1899 Hoffenheim": "TSG Hoffenheim",
    "FC St. Pauli 1910": "FC St. Pauli",
}


def canonical(name: str) -> str:
    """Return the canonical spelling of a club name.

    Unknown names are returned unchanged, so new clubs need no registration.
    """
    return ALIASES.get(name, name)


def aliases_for(canonical_name: str) -> list[str]:
    """Every upstream spelling that maps to `canonical_name` (itself included)."""
    return [canonical_name] + [k for k, v in ALIASES.items() if v == canonical_name]
