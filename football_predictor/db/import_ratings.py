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
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg

from db import validation
from db.repository import ImportOutcome, RatingsRepository

DEFAULT_SNAPSHOT = Path(__file__).resolve().parent.parent / "data" / "ratings_snapshot.json"
#: Sidecars that may declare the snapshot's effective date. The first is the
#: ratings-rebuild provenance file, the second is the one shipped with this work.
SIDECAR_NAMES = ("ratings_provenance.json", "ratings_snapshot.meta.json")
PROVENANCE_NAME = SIDECAR_NAMES[0]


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


def _read_sidecars(path: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Every readable provenance sidecar sitting next to the ratings file."""
    found: list[tuple[Path, dict[str, Any]]] = []
    for name in SIDECAR_NAMES:
        candidate = path.parent / name
        if not candidate.is_file():
            continue
        try:
            parsed = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(parsed, dict):
            found.append((candidate, parsed))
    return found


def _provenance_metadata(path: Path) -> dict[str, Any]:
    """Attach any provenance sidecar to the import metadata."""
    sidecars = _read_sidecars(path)
    if not sidecars:
        return {}
    metadata: dict[str, Any] = {
        "provenance_file": str(sidecars[0][0]),
        "provenance": sidecars[0][1],
    }
    if len(sidecars) > 1:
        metadata["provenance_files"] = [str(candidate) for candidate, _ in sidecars]
    return metadata


def parse_as_of(value: object) -> datetime:
    """Accept an ISO-8601 string or a datetime; insist on a timezone."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ImportFileError(f"baseline_as_of is not an ISO-8601 timestamp: {value!r}") from exc
    else:
        raise ImportFileError(
            f"baseline_as_of must be an ISO-8601 string or datetime, got {type(value).__name__}"
        )
    if parsed.tzinfo is None:
        raise ImportFileError(
            f"baseline_as_of must include a timezone offset, got {value!r}"
        )
    return parsed


def baseline_from_sidecar(path: Path, digest: str) -> tuple[datetime, str] | None:
    """The snapshot's declared effective date, tied to this exact file.

    A date on its own proves nothing: any snapshot could sit next to a sidecar
    describing a different one. So a sidecar-sourced date is only accepted when
    the sidecar also declares `snapshot_sha256` and it matches the file being
    imported. Replace or edit the snapshot and the sidecar stops validating,
    which is the point.

    Returns (baseline_as_of, sidecar_name) or None when no sidecar declares a date.
    """
    for candidate, parsed in _read_sidecars(path):
        value = parsed.get("baseline_as_of", parsed.get("as_of"))
        if value is None:
            continue

        declared = parsed.get("snapshot_sha256")
        if not declared or not isinstance(declared, str):
            raise ImportFileError(
                f"{candidate.name} declares an effective date but no snapshot_sha256, so it "
                f"cannot be tied to {path.name}. A date alone would validate any snapshot; "
                "add the file's SHA-256 to the sidecar."
            )
        if declared.strip().lower() != digest:
            raise ImportFileError(
                f"{candidate.name} describes a different snapshot: it declares sha256 "
                f"{declared}, but {path.name} is {digest}. The ratings file was replaced or "
                "edited after its provenance was written; regenerate the sidecar's "
                "snapshot_sha256 from the file you intend to import."
            )
        return parse_as_of(value), candidate.name
    return None


def baseline_as_of_from_sidecar(path: Path) -> datetime | None:
    """Kept for callers that only want the date. Unverified: prefer the checksum path."""
    for _candidate, parsed in _read_sidecars(path):
        for key in ("baseline_as_of", "as_of"):
            if key in parsed:
                return parse_as_of(parsed[key])
    return None


def import_ratings_file(
    repo: RatingsRepository,
    path: Path | str = DEFAULT_SNAPSHOT,
    *,
    source_kind: str = "snapshot",
    as_of: datetime | str | None = None,
) -> ImportOutcome:
    """Validate, then import a ratings file. Raises before writing on bad data.

    The baseline's effective date comes from the file's provenance sidecar. An
    operator can supply `as_of` explicitly, which is recorded as coming from an
    argument. There is no default: the import timestamp is never used in place of
    the snapshot's real cutoff, because the updater relies on that cutoff to avoid
    replaying results the baseline already contains.
    """
    file_path = Path(path)
    ratings, digest = read_ratings_file(file_path)

    # Validate up front: a bad file must fail without touching the database.
    validation.validate_ratings(ratings)

    sidecar_name = None
    if as_of is not None:
        baseline_as_of = parse_as_of(as_of)
        as_of_source = "argument"
    else:
        resolved = baseline_from_sidecar(file_path, digest)
        if resolved is None:
            baseline_as_of = None
        else:
            baseline_as_of, sidecar_name = resolved
        as_of_source = "sidecar"
        if baseline_as_of is None:
            raise ImportFileError(
                f"{file_path.name} does not declare its effective date. Add "
                '"baseline_as_of" to a provenance sidecar next to it '
                f"({SIDECAR_NAMES[1]}), or pass --as-of explicitly. The import time "
                "is not an acceptable substitute."
            )

    metadata = {
        "filename": file_path.name,
        "bytes": file_path.stat().st_size,
        "sha256": digest,
        "baseline_as_of": baseline_as_of.isoformat(),
        "as_of_source": as_of_source,
        "snapshot_sha256": digest,
        "checksum_verified": sidecar_name is not None,
        **({"as_of_sidecar": sidecar_name} if sidecar_name else {}),
        **_provenance_metadata(file_path),
    }
    return repo.import_baseline(
        ratings,
        source_kind=source_kind,
        source_path=str(file_path),
        source_sha256=digest,
        baseline_as_of=baseline_as_of,
        as_of_source=as_of_source,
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
