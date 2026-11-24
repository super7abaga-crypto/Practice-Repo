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

Working directory
-----------------
This module deliberately does NOT call os.chdir(). storage.RATINGS_FILE is a
relative path, so importing this module rebinds that module attribute to an
absolute path next to this file. Importing serve.py therefore leaves the
process working directory untouched, and ratings are found no matter where
uvicorn was launched from.

Security boundary
-----------------
This adapter is intended to run locally, on 127.0.0.1, for a single user.
It implements NO authentication and NO authorisation: anything that can reach
the port can read the same ratings the CLI can. Do not bind it to 0.0.0.0 or
put it behind a public URL. The football-data.org API key is read from the
FOOTBALL_DATA_API_KEY environment variable, is only ever used as an outbound
request header, and is never returned in a response body or sent to the
browser (health reports a boolean only).

Run:
    uvicorn serve:app --reload --port 8000
    (or: python serve.py)
"""

import base64
import hmac
import os
import shutil
import sys
from enum import Enum
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# Engine modules live next to this file. This is a sys.path change, not a
# working-directory change, and it is what lets `import serve` work from
# anywhere without side effects on the caller's cwd.
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from fastapi import FastAPI, HTTPException, Query  # noqa: E402
from fastapi.responses import FileResponse, PlainTextResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

import storage  # noqa: E402
from elo import HOME_ADVANTAGE, K_FACTOR, match_probabilities  # noqa: E402
from live_data import (  # noqa: E402
    DEFAULT_COMPETITION,
    fetch_matches,
    get_team_names,
    parse_result,
)
from storage import DEFAULT_RATING, get_rating, load_ratings  # noqa: E402

# Bind the storage module's relative filename to an absolute path once, at
# import. storage.py itself is untouched and its logic is unchanged — this
# only tells it where its file is, replacing the os.chdir() the previous
# revision relied on.
RATINGS_PATH = Path(os.environ.get("RATINGS_FILE") or (BASE_DIR / "ratings.json"))
storage.RATINGS_FILE = str(RATINGS_PATH)

# Seed-on-boot. A free Render instance has no persistent disk, so the preview
# starts from a versioned snapshot of real results instead of an empty file.
# The web app never writes ratings (recording stays CLI-only), so the snapshot
# stays valid for the life of the deployment. PREVIEW_SEED=0 disables it.
SNAPSHOT_PATH = BASE_DIR / "data" / "ratings_snapshot.json"


def seed_ratings_if_missing() -> bool:
    """Copy the snapshot into place if there is no ratings file yet."""
    if os.environ.get("PREVIEW_SEED", "1") == "0":
        return False
    if RATINGS_PATH.exists() or not SNAPSHOT_PATH.exists():
        return False
    RATINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SNAPSHOT_PATH, RATINGS_PATH)
    return True

WEB_DIR = BASE_DIR / "web"


class Competition(str, Enum):
    """Competition codes supported by football-data.org's free tier.

    Kept in step with the codes documented in live_data.py. An Enum here means
    FastAPI rejects anything else with 422 before the handler runs, so an
    unsupported code can never reach the upstream API.
    """

    PL = "PL"    # Premier League
    PD = "PD"    # La Liga
    BL1 = "BL1"  # Bundesliga
    SA = "SA"    # Serie A
    FL1 = "FL1"  # Ligue 1


app = FastAPI(
    title="football_predictor web adapter",
    description=(
        "Read-only JSON view over the existing Elo engine. Runs locally with no "
        "authentication; a deployed preview must set PREVIEW_USER and "
        "PREVIEW_PASS, which enables HTTP Basic auth on every route."
    ),
    version="1.2.0",
)

# --- preview authentication -------------------------------------------------
# The adapter is read-only, but it still serves the ratings dataset, so a
# public deployment must not be reachable anonymously. Credentials come from
# the environment only: never written to disk, never logged, never returned.

def _credentials() -> tuple[str, str] | None:
    user = os.environ.get("PREVIEW_USER", "")
    password = os.environ.get("PREVIEW_PASS", "")
    return (user, password) if user and password else None


def _auth_configured() -> bool:
    return _credentials() is not None


@app.middleware("http")
async def require_basic_auth(request, call_next):
    creds = _credentials()
    if creds is None:
        # No credentials configured (local development): nothing to enforce.
        return await call_next(request)

    expected = "Basic " + base64.b64encode(
        f"{creds[0]}:{creds[1]}".encode()
    ).decode()
    supplied = request.headers.get("authorization", "")
    # compare_digest keeps the comparison constant-time.
    if not hmac.compare_digest(supplied, expected):
        return PlainTextResponse(
            "Authentication required.",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="football_predictor preview"'},
        )
    return await call_next(request)


# Fail closed: a public deployment that forgets its credentials must not start
# unauthenticated. Locally this stays unset, so `uvicorn serve:app` just works.
if os.environ.get("PREVIEW_ENFORCE_AUTH") == "1" and not _auth_configured():
    raise RuntimeError(
        "PREVIEW_ENFORCE_AUTH=1 but PREVIEW_USER/PREVIEW_PASS are unset. "
        "Refusing to start an unauthenticated public deployment."
    )

SEEDED_ON_BOOT = seed_ratings_if_missing()


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _api_key() -> str | None:
    return os.environ.get("FOOTBALL_DATA_API_KEY") or None


def _redact(text: str) -> str:
    """Strip the API key out of any string that might be echoed to a client."""
    key = _api_key()
    if key and key in text:
        return text.replace(key, "***")
    return text


def _lean(probs: dict, home: str, away: str) -> dict:
    """Presentation only: which of the three outcomes is most likely."""
    labels = {
        "home_win": f"{home} win",
        "draw": "Draw",
        "away_win": f"{away} win",
    }
    ranked = sorted(probs.items(), key=lambda kv: kv[1], reverse=True)
    top, second = ranked[0], ranked[1]
    return {
        "outcome": top[0],
        "label": labels[top[0]],
        "probability": round(top[1], 4),
        "margin_over_next": round(top[1] - second[1], 4),
    }


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------

@app.get("/api/health")
def health():
    data = load_ratings()
    return {
        "status": "ok",
        "ratings_count": len(data),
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
    teams = sorted(
        ({"team": t, "rating": r} for t, r in data.items()),
        key=lambda x: x["rating"],
        reverse=True,
    )
    return {
        "count": len(teams),
        "teams": teams,
        "min": min((t["rating"] for t in teams), default=None),
        "max": max((t["rating"] for t in teams), default=None),
        "default_rating": DEFAULT_RATING,
    }


@app.get("/api/predict")
def predict(
    home: str = Query(..., min_length=1, max_length=80),
    away: str = Query(..., min_length=1, max_length=80),
):
    home, away = home.strip(), away.strip()
    if home.casefold() == away.casefold():
        raise HTTPException(
            status_code=400,
            detail={
                "code": "same_team",
                "message": "A team cannot play itself. Pick two different teams.",
            },
        )

    data = load_ratings()
    home_rating = get_rating(data, home)
    away_rating = get_rating(data, away)
    probs = match_probabilities(home_rating, away_rating)

    return {
        "home_team": home,
        "away_team": away,
        "home_rating": round(home_rating, 1),
        "away_rating": round(away_rating, 1),
        "rating_gap": round(home_rating - away_rating, 1),
        "home_is_unrated": home not in data,
        "away_is_unrated": away not in data,
        "probabilities": probs,
        "lean": _lean(probs, home, away),
    }


@app.get("/api/matches")
def matches(
    competition: Competition = Query(
        Competition(DEFAULT_COMPETITION),
        description="One of PL, PD, BL1, SA, FL1.",
    ),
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
        raw = fetch_matches(
            key, competition.value, date_from=date_from, date_to=date_to
        )
    except Exception as exc:  # network / auth / rate limit from the client
        raise HTTPException(
            status_code=502,
            detail={
                "code": "upstream_error",
                "message": _redact(f"football-data.org request failed: {exc}"),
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
        "competition": competition.value,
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

    # Local-only by default. Binding elsewhere would expose an unauthenticated
    # read-only API, which this project deliberately does not do.
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))
