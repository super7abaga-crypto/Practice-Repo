"""
serve.py — read-only HTTP adapter for the football_predictor CLI.

This file is ADDITIVE. It contains no prediction logic of its own: every
number it returns comes from the existing engine modules, called exactly
the way main.py calls them.

    elo.match_probabilities()   -> probabilities
    storage.load_ratings()      -> the same ratings.json the CLI uses
    live_data.fetch_matches()   -> the same football-data.org client

Nothing in elo.py, storage.py, live_data.py or main.py is modified. The CLI
keeps working unchanged; this simply exposes the same functions over HTTP so
a browser can use them.

Run:
    uvicorn serve:app --reload --port 8000
    (or: python serve.py)

The API key is read from FOOTBALL_DATA_API_KEY, same variable main.py reads.
"""

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# storage.RATINGS_FILE is a relative path ("ratings.json"), so the process has
# to sit in this directory for the adapter to read the same file the CLI does.
# This is a runtime concern of the adapter; storage.py itself is untouched.
os.chdir(BASE_DIR)
sys.path.insert(0, str(BASE_DIR))

from fastapi import FastAPI, HTTPException, Query  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from elo import HOME_ADVANTAGE, K_FACTOR, match_probabilities  # noqa: E402
from live_data import (  # noqa: E402
    DEFAULT_COMPETITION,
    fetch_matches,
    get_team_names,
    parse_result,
)
from storage import DEFAULT_RATING, get_rating, load_ratings  # noqa: E402

WEB_DIR = BASE_DIR / "web"

app = FastAPI(
    title="football_predictor web adapter",
    description="Read-only JSON view over the existing Elo engine.",
    version="1.0.0",
)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _api_key() -> str | None:
    key = os.environ.get("FOOTBALL_DATA_API_KEY")
    return key.strip() if key else None


def _lean(probs: dict, home: str, away: str) -> dict:
    """
    Presentation only: names whichever of the three outcomes is highest.

    This does not decide anything the engine did not already decide — it
    picks the max of the three probabilities match_probabilities() returned.
    """
    labels = {
        "home_win": f"{home} win",
        "draw": "Draw",
        "away_win": f"{away} win",
    }
    key = max(probs, key=probs.get)
    ordered = sorted(probs.values(), reverse=True)
    return {
        "outcome": key,
        "label": labels[key],
        "probability": probs[key],
        # how far ahead the favourite is of the runner-up, in percentage points
        "margin_over_next": ordered[0] - ordered[1],
    }


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------

@app.get("/api/health")
def health():
    ratings = load_ratings()
    return {
        "status": "ok",
        "ratings_count": len(ratings),
        "api_key_configured": _api_key() is not None,
        "default_competition": DEFAULT_COMPETITION,
        "engine": {
            "home_advantage": HOME_ADVANTAGE,
            "k_factor": K_FACTOR,
            "default_rating": DEFAULT_RATING,
        },
    }


@app.get("/api/ratings")
def ratings():
    data = load_ratings()
    teams = [{"team": t, "rating": r} for t, r in data.items()]
    teams.sort(key=lambda x: x["rating"], reverse=True)
    values = [t["rating"] for t in teams]
    return {
        "count": len(teams),
        "teams": teams,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "default_rating": DEFAULT_RATING,
    }


@app.get("/api/predict")
def predict(
    home: str = Query(..., min_length=1, max_length=80),
    away: str = Query(..., min_length=1, max_length=80),
):
    home, away = home.strip(), away.strip()
    if not home or not away:
        raise HTTPException(status_code=400, detail="Both team names are required.")
    if home.casefold() == away.casefold():
        raise HTTPException(status_code=400, detail="Pick two different teams.")

    data = load_ratings()
    home_rating = get_rating(data, home)
    away_rating = get_rating(data, away)

    probs = match_probabilities(home_rating, away_rating)

    return {
        "home_team": home,
        "away_team": away,
        "home_rating": home_rating,
        "away_rating": away_rating,
        "rating_gap": home_rating - away_rating,
        # True when the team is not in ratings.json yet and is being scored at
        # the 1500 default — the UI says so rather than pretending otherwise.
        "home_is_unrated": home not in data,
        "away_is_unrated": away not in data,
        "probabilities": probs,
        "lean": _lean(probs, home, away),
    }


@app.get("/api/matches")
def matches(
    competition: str = Query(DEFAULT_COMPETITION, min_length=2, max_length=6),
    date_from: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
):
    key = _api_key()
    if key is None:
        # Not an error in the app — it is a missing configuration. The UI turns
        # this into an actionable empty state instead of a stack trace.
        raise HTTPException(
            status_code=503,
            detail={
                "code": "api_key_missing",
                "message": "Live fixtures need a football-data.org API key.",
                "how": "Set FOOTBALL_DATA_API_KEY and restart the server. "
                       "Free key: https://www.football-data.org/client/register",
            },
        )

    try:
        raw = fetch_matches(key, competition, date_from=date_from, date_to=date_to)
    except Exception as exc:  # network / auth / rate limit from the client
        raise HTTPException(
            status_code=502,
            detail={
                "code": "upstream_error",
                "message": f"football-data.org request failed: {exc}",
            },
        )

    data = load_ratings()
    out = []
    for m in raw:
        home_team, away_team = get_team_names(m)
        result = parse_result(m)
        probs = match_probabilities(
            get_rating(data, home_team), get_rating(data, away_team)
        )
        out.append(
            {
                "home_team": home_team,
                "away_team": away_team,
                "utc_date": m.get("utcDate"),
                "status": m.get("status"),
                "result": result,          # None until the match is finished
                "probabilities": probs,
                "lean": _lean(probs, home_team, away_team),
            }
        )

    return {
        "competition": competition,
        "count": len(out),
        "finished": sum(1 for m in out if m["result"]),
        "matches": out,
    }


# --------------------------------------------------------------------------
# static frontend
# --------------------------------------------------------------------------

@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))
