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
