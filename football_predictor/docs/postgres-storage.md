# Persistent PostgreSQL storage (Phase 1)

**Status:** implemented on `feature/postgres-storage`, review only.
Not merged. Not deployed. The live website does not use any of it yet.

This document covers what the storage layer is, what it guarantees, how to run
it, and what it deliberately does not do. Phase 2 (scheduled Elo updates) and
Phase 3 (head-to-head) build on it and are not part of this change.

---

## 1. Why this exists

Before this change, ratings lived in one JSON file that the website reseeded from
a versioned snapshot at boot. That is fine for a read-only preview and wrong for
anything that accumulates history:

* Render's free plan has no persistent disk, so a written rating file disappears
  on the next deploy or restart.
* Nothing recorded *when* a rating changed or *why*, so a number could not be
  explained after the fact.
* There was no way to say "this fixture has already been counted", which is the
  whole basis of a safe scheduled updater.

Phase 1 fixes the foundation only. Nothing about prediction maths changed:
`elo.py`, `storage.py`, `live_data.py` and `serve.py` are untouched.

---

## 2. What is stored

| Table | Holds | Notable constraints |
| --- | --- | --- |
| `teams` | one row per club: canonical name, display name, competition | `canonical_name` UNIQUE; names cannot be blank |
| `rating_imports` | provenance for each baseline import: kind, path, SHA-256, team count, metadata, **`baseline_as_of`**, `as_of_source` | `source_sha256` UNIQUE, so the same file cannot be imported twice |
| `ratings` | current `rating`, `baseline_rating`, `baseline_import_id`, `matches_applied` | value range 0..4000; `matches_applied >= 0` |
| `fixtures` | every fixture seen: provider id, competition, season, kickoff, status, teams, score, result, raw payload | `provider_fixture_id` UNIQUE; a team cannot play itself; result must agree with the score |
| `rating_updates` | append-only history: fixture, teams, score, result, ratings before and after, timestamp | **`fixture_id` UNIQUE** |
| `fixture_processing` | ledger of every fixture looked at: `applied`, `skipped`, `failed`, attempts, last error | one row per fixture; a failed row must carry a reason |
| `fixture_corrections` | differences reported for a fixture that has already moved ratings: changed fields, stored and incoming values, review status | one pending row per distinct payload; a reviewed row must carry a timestamp |
| `fixture_corrections` | the review queue for provider data that changed after a fixture was counted: changed fields, stored and incoming values, payload fingerprint |
| `schema_migrations` | applied migration version + checksum | version PRIMARY KEY |

### Why `ratings` has both `rating` and `baseline_rating`

`baseline_rating` is what the team was seeded with, together with
`baseline_import_id` pointing at the import that supplied it. `rating` is the
live value. A team that has never had a result applied keeps
`rating = baseline_rating` and `matches_applied = 0`, which is what makes
"initial" and "updated" distinguishable without a mutable flag. A club first seen
in a fixture gets a row at the engine default with `baseline_import_id = NULL`,
so a default is visibly a default and not an imported number.

### Why `rating_updates.fixture_id` is UNIQUE

That single constraint is the exactly-once guarantee. It survives retries,
duplicate schedules, two racing workers, and a process that dies mid-transaction.
Everything else in the updater is convenience around it.

### What a claim row means

Only `status = 'applied'` means the fixture's result has moved the ratings. It is
final: a replay returns `already_applied` and writes nothing.

`skipped` and `failed` mean the earlier attempt did **not** count the fixture, so
they are retry states, not completion states. A retry takes the claim over with
`ON CONFLICT (fixture_id) DO UPDATE ... WHERE status <> 'applied'`, which bumps
`attempts` and clears `last_error`. The guard lives in the SQL, so two concurrent
retries serialise on the locked row and exactly one of them proceeds; the other
returns `already_applied`. If the retry itself fails, the upgrade rolls back with
it and the row stays `failed`, still retryable.

The updater's retry query joins `fixture_processing` on `status = 'applied'`, so
failed and skipped fixtures stay in the list until an attempt actually succeeds.

---

## 3. Guarantees, and how each one is enforced

| Guarantee | Mechanism | Test |
| --- | --- | --- |
| A fixture moves ratings at most once | claim row in `fixture_processing` + UNIQUE `rating_updates.fixture_id`, both inside one transaction | `test_fixture_cannot_update_ratings_twice`, `test_a_second_worker_that_already_claimed_the_fixture_is_a_no_op` |
| Only `applied` counts as processed | claim guard `WHERE status <> 'applied'`; retry list joins on `status = 'applied'` | `tests/test_db_claim_state.py` (14 tests) |
| A crash leaves nothing half-done | claim, history row and rating update share one transaction | `test_a_failure_mid_apply_leaves_nothing_half_done_and_can_be_retried` |
| An interrupted job resumes safely | rollback means the fixture is simply unprocessed, so the retry applies it | same test, second half |
| Existing ratings are never silently reset | import skips teams with `matches_applied > 0` and counts them as `preserved` | `test_import_never_overwrites_a_rating_that_has_been_updated` |
| A bad import writes nothing | validation runs before the first statement | `test_invalid_ratings_are_rejected_before_any_write` |
| A database outage is not a silent default | `DatabaseUnavailable` is raised; nothing returns 1500-rated teams | `test_repository_on_a_dead_connection_raises_instead_of_defaulting` |
| An edited migration cannot silently diverge | checksum compared on every run | `test_editing_an_applied_migration_is_refused` |
| The engine is reused, not rewritten | `update_ratings()` is imported from `elo.py` | `test_ratings_maths_matches_the_engine`, `test_database_ratings_produce_the_same_probabilities_as_the_file` |
| A processed fixture cannot be silently rewritten | repository queues a correction; database triggers refuse the UPDATE and the DELETE | `test_corrected_score_is_queued_not_written`, `test_database_refuses_a_direct_update_of_a_processed_fixture`, `test_database_refuses_deleting_a_processed_fixture` |
| A baseline cannot be applied without its real cutoff | `baseline_as_of` required at import; no default and no substitution of the import time | `test_a_file_without_a_declared_date_is_refused`, `test_import_records_the_snapshots_own_effective_date` |
| A fixture inside the baseline is never replayed | `FixtureBeforeBaseline` guard before any write; updater query filters by cutoff | `test_a_fixture_on_the_cutoff_is_refused`, `test_unprocessed_fixtures_respect_the_cutoff` |

---

## 3a. Corrections and the baseline cutoff (review round 2)

Two behaviours were added after the first review. Both exist because a rating
history is only worth keeping if it cannot be quietly rewritten.

### A processed fixture is history

Once a fixture has a row in `rating_updates`, its protected columns
(`competition`, `season`, `matchday`, `utc_date`, `status`, both team ids, both
goal counts, `result`) are frozen. If the provider later sends a different score,
result, kickoff or set of teams, `apply_fixture_result()`:

1. compares the incoming payload with the stored row, field by field;
2. writes a row to `fixture_corrections` with the stored and incoming values,
   the changed fields and a fingerprint of the payload;
3. leaves the fixture, its `rating_updates` row and both ratings exactly as they
   were, and returns `reason="correction_pending"`.

The same payload reported twice produces one row, not a growing pile. Reviewing a
correction (`db.cli review-correction <id> --status acknowledged|rejected`) records
the decision and nothing else: Phase 1 has no rating-reversal path, and inventing
one silently is exactly what this queue exists to prevent.

Two triggers enforce the same rule below the application layer, so a future
script, a migration or a manual `UPDATE` cannot bypass it:

* `fixtures_immutable_after_processing` — refuses any protected-column change on
  a fixture that has rating history.
* `fixtures_no_delete_after_processing` — refuses deleting one, which would
  cascade into `rating_updates`.

A fixture that is stored but has never been counted (a scheduled fixture that has
now been played, for example) is not history yet and can still be refreshed.

### The baseline's effective date

`rating_imports.baseline_as_of` is the instant the snapshot is effective from,
recorded separately from `imported_at`. They answer different questions: a file
generated on 23 December can be imported in January, and the updater must replay
fixtures after the snapshot's cutoff, not after the import.

The value comes from the file's provenance sidecar
(`data/ratings_snapshot.meta.json`, or `ratings_provenance.json` if present) and is
recorded with `as_of_source = 'sidecar'`. An operator may pass `--as-of`
explicitly, which is recorded as `as_of_source = 'argument'`. There is no default:
without a declared date the import is refused, because the import timestamp is not
the snapshot's effective date.

`apply_fixture_result()` refuses any fixture whose kickoff is on or before the
cutoff, before writing anything, with `FixtureBeforeBaseline`. That is what makes
"the snapshot already contains this result" impossible to get wrong.
`unprocessed_fixtures_after_baseline()` is the query Phase 2 will use; it excludes
the cutoff by construction.

---

## 4. Running it

### Environment

One variable, no defaults and no credentials in code:

```bash
export MATCHLAB_DATABASE_URL="postgresql://user:password@host:5432/database"
```

`DATABASE_URL` is accepted as a fallback because that is the name Render injects.
If neither is set, the CLI and repository raise `DatabaseNotConfigured` rather
than guessing a local database.

### Commands

```bash
cd football_predictor
pip install -r requirements-db.txt

python3 -m db.cli status     # connection, row counts, pending migrations
python3 -m db.cli migrate    # apply pending migrations (safe to re-run)
python3 -m db.cli import     # import data/ratings_snapshot.json
python3 -m db.cli verify     # compare stored baselines with the file
python3 -m db.cli history    # recent rating updates, optionally for one team
python3 -m db.cli corrections              # fixtures awaiting manual review
python3 -m db.cli review-correction 3 --status acknowledged --note "checked"
```

`migrate` is safe to run on every boot: it applies only what is missing and takes
a Postgres advisory lock so two processes cannot migrate at once.

### Importing the existing ratings

The importer reads the same file the website already ships, records its SHA-256,
and stores each rating verbatim. It does not recompute anything.

* Same file imported twice: the second run reports "already imported" and writes
  nothing.
* A team whose rating has already been moved by a result is never overwritten; it
  is counted as `preserved`.
* A team still sitting on its baseline is refreshed to the file's value, which is
  what makes a corrected snapshot safe to import.
* `data/ratings_provenance.json`, if present (added by the ratings-rebuild work),
  is attached to the import as metadata. Its absence is fine.

`db.cli verify` is the evidence command: it compares stored baselines against the
file and exits non-zero on any difference.

---

## 4a. Connection ownership, append-only history, snapshot checksums

**Connection ownership.** The repository owns its connection. `db.connection.connect()` opens in autocommit, so a read cannot leave an implicit transaction behind; that is what makes a later `with conn.transaction()` a real transaction instead of a savepoint, and it is why a read-then-write sequence is durable without anyone committing on another caller's behalf. `RatingsRepository` refuses a connection opened with autocommit off, and every public write refuses to run while a transaction it did not start is in progress, raising `ConnectionNotOwned` instead of committing that work. The repository is the unit of atomicity; callers must not try to wrap several repository writes in one transaction.

**Append-only history.** `rating_updates` is protected by triggers: UPDATE, DELETE and TRUNCATE all raise. Corrections are recorded in `fixture_corrections` for human review, and no path in this phase reverses or recalculates a rating. A processed fixture also cannot be deleted, because the cascade would erase its history.

**Snapshot checksums.** A sidecar's `baseline_as_of` is only accepted when the sidecar also declares `snapshot_sha256` and it matches the file being imported. A date alone would validate any snapshot, so replacing or editing the ratings file invalidates its provenance until the sidecar is regenerated. An explicit `--as-of` is an operator assertion and is recorded as `as_of_source='argument'`.

## 5. Tests

The storage tests need a real PostgreSQL server. Constraints, transactions and
`FOR UPDATE` locking are the behaviour under test, so a fake would prove nothing.

```bash
export MATCHLAB_TEST_DATABASE_URL="postgresql://postgres@localhost:5432/matchlab_test"
cd football_predictor
python3 -m pytest tests/ -q
```

Without that variable the storage tests skip with an explicit reason, and the
rest of the suite runs unchanged. Each test creates and drops its own schema
(`t_<random>`), so a shared database is safe and nothing touches `public`.

CI runs the same suite against a `postgres:16` service container, so the evidence
is reproducible rather than local-only.

---

## 6. What this change deliberately does not do

* **It does not touch the website.** `serve.py` still reads `ratings.json` and the
  snapshot. No public route, response shape or prediction number changes.
* **It does not schedule anything.** No cron job, no background worker, no writes
  from the running service. That is Phase 2, and it needs a decision about where
  it runs (see §7).
* **It does not add head-to-head.** Phase 3, and only if backtesting shows an
  improvement.
* **It does not change the engine.** `elo.py`, `storage.py`, `live_data.py` and
  `main.py` are byte-identical to `main`.
* **It does not create production infrastructure.** No Render database, no
  production environment variables, no deploy.

---

## 7. Open questions for the next phase

1. **Where does the scheduled job run?** Options: a Render Cron Job (needs a paid
   instance and a database), a GitHub Actions schedule (free, but delayed and
   disabled after 60 days of repository inactivity), or an in-process scheduler
   on a paid web instance. Phase 2 needs one of these chosen explicitly.
2. **Free-tier database lifetime.** A free Render Postgres expires after about 30
   days, so a production database is either paid or externally hosted. That is a
   cost decision, not a technical one.
3. **Canonical team names.** The ratings-rebuild work (PR #5) adds
   `team_names.py` and a canonical-name layer. This schema stores a
   `canonical_name` per team and a separate `display_name`, which is where that
   work should plug in rather than duplicating the mapping.
4. **Attribution.** football-data.org attribution is still not live on the public
   site (open compliance item R-04). Storing their payloads does not change that
   obligation.
5. **Which baseline a replay starts from.** The shipped
   `data/ratings_snapshot.json` is an *end-of-period* snapshot: it already
   includes the 160 finished 2026/27 matches, and its sidecar declares that cutoff
   (`2026-12-23T13:28:00Z`). Phase 2 therefore starts from that cutoff and applies
   only later fixtures. The alternative — a pre-season baseline with the whole
   season replayed — remains available and needs only a different snapshot, but it
   is a decision about which history to reconstruct, not a code change. Either way
   the guard in §3a prevents the double count.
6. **Backfill of past seasons.** The schema can hold multiple seasons, but this
   change imports only current ratings. Replaying earlier seasons is a separate,
   reviewed job.

---

## 8. Risks

| Risk | Mitigation |
| --- | --- |
| Someone edits an applied migration | checksum check refuses to run |
| A job is scheduled twice | UNIQUE fixture claim makes the second run a no-op |
| A job dies mid-way | single transaction rolls back; the retry re-applies |
| Importing a stale file overwrites live ratings | `matches_applied > 0` rows are preserved, never rewritten |
| The website is pointed at the database before it is ready | nothing in `serve.py` imports `db`; wiring it is a separate, reviewed change |
| Credentials leak | DSN only from environment; nothing logged, `describe()` strips the password |
| Divergence from PR #5 | this branch is based on `main` and adds new files only; the one shared edit is `tests/conftest.py` |
