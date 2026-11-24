# Football Match Predictor (Elo-based)

Predicts win/draw/loss probabilities for football matches using the Elo
rating system — the same core algorithm used in chess rankings and by
real football analytics sites like ClubElo.com.

## Why not 98% accuracy?

Football has genuine randomness (deflections, red cards, refereeing
decisions), so no honest model claims near-certain predictions. Even
elite professional systems land around 50-65% accuracy on match outcomes.
This tool gives *calibrated* probabilities — realistic confidence levels,
not false certainty.

## Usage

```bash
# Predict a match (teams not seen before default to rating 1500)
python3 main.py predict "Arsenal" "Chelsea"

# Record an actual result — updates both teams' ratings
python3 main.py record "Arsenal" "Chelsea" home_win
# result must be: home_win | draw | away_win

# See all current ratings, sorted strongest to weakest
python3 main.py ratings
```

Ratings persist in `ratings.json`, created automatically on first use.

## How it works

- Every team starts at a rating of 1500.
- `elo.py` contains the core math: `expected_score()` converts a rating
  gap into a win probability using the classic Elo logistic formula.
  `match_probabilities()` extends this to three outcomes by layering a
  draw probability on top (draws are more likely between evenly matched
  teams). `update_ratings()` adjusts both teams' ratings after a real
  result — the bigger the surprise, the bigger the rating swing.
- `storage.py` persists ratings to a JSON file between runs.
- `main.py` is the command-line interface tying it together.

## Requirements

Python 3 — no external packages needed.

## Syncing real results automatically

Instead of typing `record` commands by hand, pull real finished match
results for a given date and update ratings automatically:

```bash
pip install -r requirements.txt

python3 main.py sync 2026-09-06 --league "English Premier League"
```

This uses [TheSportsDB](https://www.thesportsdb.com/api.php)'s free public
API. Matches that haven't finished yet are skipped (only final scores
update ratings) — printed as "(not finished yet)" so you can see what
was skipped and re-run `sync` later once they've concluded.

League names must match TheSportsDB's naming — check their site if a
league returns no results.

---

## Web interface

The CLI above is unchanged. A browser front end sits on top of the same
engine, for anyone who would rather click than type.

```bash
pip install -r requirements-web.txt
uvicorn serve:app --reload --port 8000
# then open http://localhost:8000
```

`serve.py` is a read-only adapter: it imports `elo.py`, `storage.py` and
`live_data.py` and exposes them as JSON. No prediction logic lives in it, and
none of the engine files were modified to make the web UI work.

| Endpoint | Returns |
| --- | --- |
| `GET /api/health` | engine constants, ratings count, whether a live-data key is set |
| `GET /api/ratings` | every team and rating, highest first |
| `GET /api/predict?home=&away=` | three-way probabilities plus the leading outcome |
| `GET /api/matches?competition=PL` | fixtures with probabilities (needs an API key) |

The fixtures view needs `FOOTBALL_DATA_API_KEY` in the environment, exactly as
the CLI's `sync` command does. Without it the page says so instead of failing.

Tests: `pytest -q`

### Security boundary

This adapter is for **local use**. It binds `127.0.0.1` by default and
implements **no authentication**: anything that can reach the port can read the
same ratings the CLI can. Do not bind it to `0.0.0.0` or publish it on a public
URL.

`FOOTBALL_DATA_API_KEY` is used only as an outbound request header. It is never
returned in a response body, never sent to the browser (`/api/health` reports a
boolean), and is stripped from upstream error messages if a client library ever
echoes it.

`/api/matches` accepts only `PL`, `PD`, `BL1`, `SA` and `FL1`. Any other value
is rejected with `422` before a request is made to football-data.org.

### What stays CLI-only

Recording results (`main.py record`) is not exposed over HTTP, because it writes
to `ratings.json` and therefore changes ratings. Predictions, ratings and
fixtures are read-only. Adding a write endpoint would change the rating update
path and needs approval first.

### Deploying a protected preview

The adapter serves the ratings dataset, so a public deployment must not be
reachable anonymously. These environment variables control that:

| Variable | Effect |
| --- | --- |
| `PREVIEW_USER`, `PREVIEW_PASS` | enable HTTP Basic auth on **every** route |
| `PREVIEW_ENFORCE_AUTH=1` | refuse to start if the two above are missing |
| `RATINGS_FILE` | storage path (default: `ratings.json` beside `serve.py`) |
| `PREVIEW_SEED=0` | disable seeding from `data/ratings_snapshot.json` |

With credentials set, `/`, `/styles.css`, `/app.js` and every `/api/*` route
return `401` until the browser supplies them. Credentials are read from the
environment only and are never logged or returned.

A free Render instance has no persistent disk, so on first boot the adapter
copies `data/ratings_snapshot.json` into place if no ratings file exists. That
snapshot is real engine output (see `data/README.md`), and because the web app
never writes ratings, it stays valid for the life of the preview.
