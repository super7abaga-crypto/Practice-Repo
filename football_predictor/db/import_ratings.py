"""db.import_ratings — move the existing ratings into Postgres without changing them.

The migration path has to answer one question honestly: *where did this number
come from?* So an import records the source path, its SHA-256 and the time, and
stores the ratings verbatim. Nothing is recomputed, nothing is invented, and a
second run of the same file is a no-op rather than a second copy.

If `data/ratings_provenance.json` exists (added by the ratings-rebuild work), its
contents are attached to the import as metadata so the database carries the same
provenance the file does. Its absence is fine.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import psycopg

from db import validation
from db.repository import ImportOutcome, RatingsRepository

DEFAULT_SNAPSHOT = Path(__file__).resolve().parent.parent / "data" / "ratings_snapshot.json"
PROVENANCE_NAME = "ratings_provenance.json"


class ImportFileError(RuntimeError):
    """The ratings file is missing, unreadable or not the shape we expect."""


def read_ratings_file(path: Path) -> tuple[dict[str, Any], str]:
    """Return (ratings, sha256). The digest is over the raw bytes, not the parse."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise ImportFileError(f"Ratings file not found: {path}") from exc
    except OSError as exc:
        raise ImportFileError(f"Could not read {path}: {exc}") from exc

    digest = hashlib.sha256(raw).hexdigest()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ImportFileError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ImportFileError(
            f"{path} must contain a JSON object of team -> rating, got {type(data).__name__}"
        )
    return data, digest


def _provenance_metadata(path: Path) -> dict[str, Any]:
    """Attach ratings_provenance.json when it sits next to the ratings file."""
    candidate = path.parent / PROVENANCE_NAME
    if not candidate.is_file():
        return {}
    try:
        parsed = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"provenance_file": str(candidate), "provenance_parse_error": True}
    return {"provenance_file": str(candidate), "provenance": parsed}


def import_ratings_file(
    repo: RatingsRepository,
    path: Path | str = DEFAULT_SNAPSHOT,
    *,
    source_kind: str = "snapshot",
) -> ImportOutcome:
    """Validate, then import a ratings file. Raises before writing on bad data."""
    file_path = Path(path)
    ratings, digest = read_ratings_file(file_path)

    # Validate up front: a bad file must fail without touching the database.
    validation.validate_ratings(ratings)

    metadata = {
        "filename": file_path.name,
        "bytes": file_path.stat().st_size,
        "sha256": digest,
        **_provenance_metadata(file_path),
    }
    return repo.import_baseline(
        ratings,
        source_kind=source_kind,
        source_path=str(file_path),
        source_sha256=digest,
        metadata=metadata,
    )


def verify_preserved(repo: RatingsRepository, path: Path | str = DEFAULT_SNAPSHOT) -> list[str]:
    """Compare stored baselines against the file; return human-readable diffs.

    An empty list means every team in the file is stored with exactly the rating
    the file states. Teams updated since the import are reported separately,
    because their current rating is *supposed* to differ from the baseline.
    """
    file_path = Path(path)
    ratings, _ = read_ratings_file(file_path)
    cleaned = validation.validate_ratings(ratings)

    differences: list[str] = []
    for team, expected in cleaned.items():
        row = repo.get_rating_row(team)
        if row is None:
            differences.append(f"{team}: missing from database (file says {expected})")
            continue
        if abs(row["baseline_rating"] - float(expected)) > 0.001:
            differences.append(
                f"{team}: baseline {row['baseline_rating']} != file {expected}"
            )
        if row["is_baseline"] and abs(row["rating"] - float(expected)) > 0.001:
            differences.append(f"{team}: rating {row['rating']} != file {expected}")
    return differences


def pending_from_provider(repo: RatingsRepository, conn: psycopg.Connection) -> int:
    """Count fixtures stored but not yet applied. Phase 2 consumes this."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) AS n FROM fixtures f "
            "LEFT JOIN fixture_processing p ON p.fixture_id = f.id "
            "WHERE f.result IS NOT NULL AND p.fixture_id IS NULL"
        )
        return int(cur.fetchone()["n"])
