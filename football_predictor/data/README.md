# Ratings snapshots

A snapshot is used to seed a deployment that has no persistent disk. It is
**not** invented data: it is the output of this project's own
`elo.update_ratings()`, replayed over real finished matches in chronological
order.

## Files

| File | What it is |
| --- | --- |
| `ratings_snapshot.json` | **Active.** 190 clubs from 5,938 finished matches across 8 competitions and 3 seasons. |
| `ratings_snapshot.bundesliga-2025-26.json` | **Preserved previous snapshot.** 18 Bundesliga clubs from 306 openligadb matches. Kept for rollback. |
| `ratings_provenance.json` | Per-club match counts, competitions, date range and provisional flag. |

## Provenance of the active snapshot

- Source: **football-data.org v4** — one source for the whole timeline, so
  club names and results are internally consistent.
- Competitions: `PL, PD, BL1, SA, FL1, CL, DED, PPL`
- Seasons: `2024/25, 2025/26, 2026/27` (to date)
- 5,938 finished matches, merged and sorted by kickoff time, then replayed
  through `elo.update_ratings()` with the unchanged `K_FACTOR` and
  `HOME_ADVANTAGE`.
- Alias map applied before replay so one club is not stored twice:
  `TSG 1899 Hoffenheim → TSG Hoffenheim`, `FC St. Pauli 1910 → FC St. Pauli`.
- Clubs with fewer than **10** finished matches are flagged `provisional`.

## Regenerating

```bash
export FOOTBALL_DATA_API_KEY=...
python3 tools/build_ratings.py --cache-dir .cache/ratings
```

The run is deterministic: same inputs, same snapshot. Responses are cached in
`--cache-dir`, so re-running with `--offline` reproduces a snapshot without
touching the network. The free tier allows 10 requests/minute; the tool paces
itself and backs off on HTTP 429.

To measure what a new snapshot changes:

```bash
python3 tools/compare_snapshots.py \
    --before data/ratings_snapshot.bundesliga-2025-26.json \
    --after  data/ratings_snapshot.json \
    --cache-dir .cache/ratings
```

## Rollback

The previous snapshot is committed alongside the new one. To revert:

```bash
git revert <snapshot-commit>      # or restore the preserved file:
cp data/ratings_snapshot.bundesliga-2025-26.json data/ratings_snapshot.json
```

Because the service has no disk, a restart re-seeds from whichever snapshot is
committed — rollback is immediate and needs no data migration.

The web app never writes ratings — recording results is CLI-only — so a seeded
file stays stable for the life of a read-only deployment. Set `PREVIEW_SEED=0`
to disable seeding, or `RATINGS_FILE=/some/path` to point at real storage.

## Licensing

Football data is provided by the Football-Data.org API. Their terms require the
attribution shown in the site footer (§7.1) and forbid storing API credentials
in public repositories (§6). See `docs/ratings-rebuild.md` for the full
permission review.
