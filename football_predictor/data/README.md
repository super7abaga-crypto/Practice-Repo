# data/ratings_snapshot.json

A snapshot of `ratings.json`, used to seed a deployment that has no persistent
disk. It is **not** invented data: it is the output of this project's own
`elo.update_ratings()` after replaying **306 finished Bundesliga matches** from
the 2025/26 season, in chronological order.

Provenance:

- Source results: `https://api.openligadb.de/getmatchdata/bl1/2025` (public, no key)
- Only matches with `matchIsFinished` and a final result (`resultTypeID == 2`)
- Each result applied through `elo.update_ratings()`, the same function
  `main.py record` calls, with the same `K_FACTOR` and `HOME_ADVANTAGE`

To regenerate with your own competition, use the CLI against football-data.org:

```bash
export FOOTBALL_DATA_API_KEY=...
python3 main.py backfill 2025-08-01 2026-05-31 --competition BL1
cp ratings.json data/ratings_snapshot.json
```

The web app never writes ratings — recording results is CLI-only — so a seeded
file stays stable for the life of a read-only preview. Set `PREVIEW_SEED=0` to
disable seeding, or `RATINGS_FILE=/some/path` to point at real storage.
