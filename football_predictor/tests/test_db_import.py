"""Import tests: existing ratings arrive unchanged, with provenance, once."""

import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("psycopg")

from db import import_ratings
from db.import_ratings import ImportFileError, import_ratings_file, read_ratings_file, verify_preserved
from db.validation import ValidationError
from db_support import SNAPSHOT, load_snapshot, requires_postgres

pytestmark = requires_postgres

AS_OF = datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)


def test_snapshot_is_readable_and_hashed():
    ratings, digest = read_ratings_file(SNAPSHOT)
    assert ratings == load_snapshot()
    assert len(digest) == 64
    # the shipped snapshot declares its own effective date
    from db.import_ratings import baseline_as_of_from_sidecar

    assert baseline_as_of_from_sidecar(SNAPSHOT) == datetime(
        2026, 12, 23, 13, 28, 0, tzinfo=timezone.utc
    )


def test_import_preserves_every_rating_exactly(store):
    repo, _ = store
    outcome = import_ratings_file(repo, SNAPSHOT)
    expected = load_snapshot()

    assert outcome.created is True
    assert outcome.inserted == len(expected)
    assert outcome.preserved == 0

    stored = repo.get_ratings()
    assert stored == {team: float(value) for team, value in expected.items()}
    assert verify_preserved(repo, SNAPSHOT) == []


def test_import_records_provenance(store):
    repo, _ = store
    outcome = import_ratings_file(repo, SNAPSHOT)
    row = repo.get_rating_row("Arsenal FC")

    assert row["baseline_import_id"] == outcome.import_id
    assert row["source_kind"] == "snapshot"
    assert row["source_path"].endswith("ratings_snapshot.json")
    assert len(row["source_sha256"]) == 64
    assert isinstance(row["imported_at"], datetime)
    assert row["is_baseline"] is True


def test_reimporting_the_same_file_changes_nothing(store):
    repo, _ = store
    first = import_ratings_file(repo, SNAPSHOT)
    second = import_ratings_file(repo, SNAPSHOT)

    assert first.created is True
    assert second.created is False
    assert second.import_id == first.import_id
    assert second.inserted == second.refreshed == second.preserved == 0
    assert repo.get_ratings() == {t: float(v) for t, v in load_snapshot().items()}


def test_import_never_overwrites_a_rating_that_has_been_updated(store, tmp_path):
    """The core preservation rule: a moved rating is not reset by a re-import."""
    repo, _ = store
    # An early cutoff so the fixture below is legitimately replayable; the
    # shipped snapshot's own cutoff is December and would (correctly) refuse it.
    import_ratings_file(repo, SNAPSHOT, as_of=AS_OF)

    kickoff = datetime(2026, 8, 21, 19, 0, tzinfo=timezone.utc)
    repo.apply_fixture_result(
        provider_fixture_id="fd-preserve",
        competition="PL",
        utc_date=kickoff,
        home_team="Arsenal FC",
        away_team="Chelsea FC",
        home_goals=4,
        away_goals=0,
        result="home_win",
    )
    moved = repo.get_rating("Arsenal FC")
    assert moved != load_snapshot()["Arsenal FC"]

    # A different file (different bytes, so a new sha256) with different numbers.
    changed = dict(load_snapshot())
    changed["Arsenal FC"] = 1234.5
    other = tmp_path / "ratings_snapshot.json"
    other.write_text(json.dumps(changed), encoding="utf-8")

    outcome = import_ratings_file(repo, other, as_of=AS_OF)
    assert outcome.created is True
    assert outcome.preserved == 2, "only the two teams that played have moved"
    assert outcome.refreshed == len(changed) - 2
    assert repo.get_rating("Arsenal FC") == moved, "an updated rating must not be reset"
    assert repo.get_rating_row("Arsenal FC")["baseline_rating"] != 1234.5


def test_import_refreshes_untouched_baselines(store, tmp_path):
    repo, _ = store
    import_ratings_file(repo, SNAPSHOT)
    changed = dict(load_snapshot())
    changed["Arsenal FC"] = 1555.5
    other = tmp_path / "ratings_snapshot.json"
    other.write_text(json.dumps(changed), encoding="utf-8")

    outcome = import_ratings_file(repo, other, as_of=AS_OF)
    assert outcome.refreshed == len(changed)
    assert repo.get_rating("Arsenal FC") == 1555.5
    assert repo.get_rating_row("Arsenal FC")["baseline_rating"] == 1555.5


def test_invalid_ratings_are_rejected_before_any_write(store, tmp_path):
    repo, conn = store
    bad = tmp_path / "ratings_snapshot.json"
    bad.write_text(json.dumps({"Arsenal FC": "not-a-number"}), encoding="utf-8")

    with pytest.raises(ValidationError):
        import_ratings_file(repo, bad)

    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM rating_imports")
        assert cur.fetchone()["n"] == 0
        cur.execute("SELECT count(*) AS n FROM teams")
        assert cur.fetchone()["n"] == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"Arsenal FC": -5},
        {"Arsenal FC": 99999},
        {"": 1500},
        {"Arsenal FC": True},
        {"Arsenal FC": None},
    ],
)
def test_each_kind_of_bad_rating_is_refused(store, tmp_path, payload):
    repo, _ = store
    bad = tmp_path / "ratings_snapshot.json"
    bad.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValidationError):
        import_ratings_file(repo, bad)


def test_missing_file_is_a_clear_error(store, tmp_path):
    repo, _ = store
    with pytest.raises(ImportFileError, match="not found"):
        import_ratings_file(repo, tmp_path / "nope.json")


def test_malformed_json_is_a_clear_error(store, tmp_path):
    repo, _ = store
    bad = tmp_path / "ratings_snapshot.json"
    bad.write_text("{ not json", encoding="utf-8")
    with pytest.raises(ImportFileError, match="not valid JSON"):
        import_ratings_file(repo, bad)


def test_json_array_is_a_clear_error(store, tmp_path):
    repo, _ = store
    bad = tmp_path / "ratings_snapshot.json"
    bad.write_text("[1500, 1600]", encoding="utf-8")
    with pytest.raises(ImportFileError, match="JSON object"):
        import_ratings_file(repo, bad)


def test_provenance_sidecar_is_attached_when_present(store, tmp_path):
    """ratings_provenance.json is optional; when it exists it is carried over."""
    repo, conn = store
    snapshot = tmp_path / "ratings_snapshot.json"
    snapshot.write_text(json.dumps({"Arsenal FC": 1600.0}), encoding="utf-8")
    digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    (tmp_path / "ratings_provenance.json").write_text(
        json.dumps(
            {
                "method": "replay",
                "matches": 160,
                "baseline_as_of": "2026-12-23T13:28:00Z",
                "snapshot_sha256": digest,
            }
        ),
        encoding="utf-8",
    )

    outcome = import_ratings_file(repo, snapshot)
    with conn.cursor() as cur:
        cur.execute("SELECT metadata FROM rating_imports WHERE id = %s", (outcome.import_id,))
        metadata = cur.fetchone()["metadata"]
    assert metadata["provenance"]["matches"] == 160
    assert metadata["filename"] == "ratings_snapshot.json"
    assert metadata["baseline_as_of"] == "2026-12-23T13:28:00+00:00"
    assert metadata["as_of_source"] == "sidecar"


def test_a_file_without_a_sidecar_needs_an_explicit_date(store, tmp_path):
    """A missing sidecar is not a licence to use the import time as the cutoff."""
    repo, _ = store
    snapshot = tmp_path / "ratings_snapshot.json"
    snapshot.write_text(json.dumps({"Arsenal FC": 1600.0}), encoding="utf-8")
    with pytest.raises(ImportFileError):
        import_ratings_file(repo, snapshot)
    outcome = import_ratings_file(repo, snapshot, as_of=AS_OF)
    assert outcome.created is True
    assert outcome.baseline_as_of == AS_OF


def test_database_ratings_produce_the_same_probabilities_as_the_file(store):
    """The engine must behave identically whichever storage feeds it."""
    from elo import match_probabilities

    repo, _ = store
    import_ratings_file(repo, SNAPSHOT)
    from_db = repo.get_ratings()
    from_file = load_snapshot()

    teams = sorted(from_file)[:6]
    for home in teams:
        for away in teams:
            if home == away:
                continue
            assert match_probabilities(from_db[home], from_db[away]) == match_probabilities(
                from_file[home], from_file[away]
            )
