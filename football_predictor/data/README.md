# data/ratings_snapshot.json

`data/ratings_snapshot.meta.json` records the snapshot's provenance and, most
importantly, `baseline_as_of`: the instant the ratings are effective from
(`2026-12-23T13:28:00Z`, when the replay was generated). Fixtures at or before that
instant are already inside these ratings and must never be applied again; the
storage layer refuses them. The metadata file is required for an import, because
the import time is not a substitute for the snapshot's own cutoff.

A snapshot of `ratings.json`, used to seed a deployment that has no persistent
disk. It is **not** invented data: it is the output of this project's own
`elo.update_ratings()` after replaying **160 finished Premier League matches**
from the 2026/27 season, in chronological order.

Provenance:

- Source results: `https://api.football-data.org/v4/competitions/PL/matches`
  (free tier, `X-Auth-Token` header)
- Range: 2026-08-01 to 2026-12-23, only matches with status `FINISHED` and a
  full-time score
- Each result applied through `elo.update_ratings()`, the same function
  `main.py record` calls, with the same `K_FACTOR` and `HOME_ADVANTAGE`
- Covers all 20 clubs in the current top flight, so no fixture falls back to
  `DEFAULT_RATING`

To regenerate with your own competition, use the CLI against football-data.org:

```bash
export FOOTBALL_DATA_API_KEY=...
python3 main.py backfill 2026-08-01 2026-12-23 --competition PL
cp ratings.json data/ratings_snapshot.json
```

The web app never writes ratings — recording results is CLI-only — so a seeded
file stays stable for the life of a read-only preview. Set `PREVIEW_SEED=0` to
disable seeding, or `RATINGS_FILE=/some/path` to point at real storage.
