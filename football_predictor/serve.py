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

import json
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
from fastapi.responses import FileResponse  # noqa: E402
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
from team_names import canonical  # noqa: E402  (shared lookup keys)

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

# Provenance for every rating: how many finished matches produced it and from
# which competitions. Optional — a deployment without the file still works,
# it simply cannot label clubs as provisional.
PROVENANCE_PATH = BASE_DIR / "data" / "ratings_provenance.json"


def load_provenance() -> dict:
    """Per-club match counts, or {} when the file is absent or unreadable."""
    try:
        payload = json.loads(PROVENANCE_PATH.read_text())
    except (OSError, ValueError):
        return {}
    clubs = payload.get("clubs")
    return clubs if isinstance(clubs, dict) else {}


def _team_detail(team: str, prov: dict) -> dict:
    """Rating metadata for one club, safe when provenance is missing.

    A club with no provenance is reported as provisional: absence of evidence
    must never be presented as a confident rating.
    """
    entry = prov.get(team) or {}
    matches = entry.get("matches")
    return {
        "matches_played": matches,
        "provisional": bool(entry.get("provisional", True)) if matches is not None else True,
        "competitions": entry.get("competitions"),
        "through": entry.get("last_match"),
    }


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

    An Enum here means FastAPI rejects anything else with 422 before the
    handler runs, so an unsupported code can never reach the upstream API.

    CL is a cup, not a league: its matches carry a `stage` (league phase,
    play-offs, round of 16, quarter-finals, semi-finals, final) rather than a
    plain matchday sequence, so stage is passed through to the client.
    """

    PL = "PL"    # Premier League
    PD = "PD"    # La Liga
    BL1 = "BL1"  # Bundesliga
    SA = "SA"    # Serie A
    FL1 = "FL1"  # Ligue 1
    CL = "CL"    # UEFA Champions League (cup: league phase, knockouts, final)


# Cup competitions report a `stage` instead of a plain matchday sequence. These
# labels are presentation only: the raw stage string is passed through as well,
# so an unrecognised future stage still renders sensibly instead of breaking.
_STAGE_LABELS = {
    "REGULAR_SEASON": "Regular season",
    "LEAGUE_STAGE": "League phase",
    "GROUP_STAGE": "Group stage",
    "PLAYOFFS": "Play-offs",
    "PLAY_OFF_ROUND": "Play-off round",
    "PRELIMINARY_ROUND": "Preliminary round",
    "FIRST_QUALIFYING_ROUND": "First qualifying round",
    "SECOND_QUALIFYING_ROUND": "Second qualifying round",
    "THIRD_QUALIFYING_ROUND": "Third qualifying round",
    "LAST_16": "Round of 16",
    "ROUND_OF_16": "Round of 16",
    "QUARTER_FINALS": "Quarter-finals",
    "SEMI_FINALS": "Semi-finals",
    "THIRD_PLACE": "Third-place match",
    "FINAL": "Final",
}


def _stage_label(stage: str | None) -> str | None:
    if not stage:
        return None
    return _STAGE_LABELS.get(stage, stage.replace("_", " ").title())


def _shootout_outcome(winner: str | None) -> str | None:
    """Map the upstream winner onto a value the UI may act on.

    Only an explicit HOME_TEAM or AWAY_TEAM may be reported as a win. DRAW,
    None, or any value we do not recognise returns None, so the interface can
    never turn missing or surprising data into an invented winner.
    """
    if winner == "HOME_TEAM":
        return "home_win"
    if winner == "AWAY_TEAM":
        return "away_win"
    return None


def _score_detail(match: dict) -> dict:
    """Score as reported upstream, including extra time and shootouts.

    Knockout ties can finish level after 120 minutes and be settled on
    penalties. parse_result() deliberately keeps its league semantics (a
    level score is a draw for rating purposes); this carries the shootout
    separately so the UI can say who actually went through.
    """
    score = match.get("score") or {}
    full = score.get("fullTime") or {}
    pens = score.get("penalties") or {}
    has_pens = pens.get("home") is not None and pens.get("away") is not None
    return {
        "home": full.get("home"),
        "away": full.get("away"),
        "duration": score.get("duration"),      # REGULAR / EXTRA_TIME / PENALTY_SHOOTOUT
        "winner": score.get("winner"),          # HOME_TEAM / AWAY_TEAM / DRAW / None
        "outcome": _shootout_outcome(score.get("winner")),
        "penalties": (
            {"home": pens.get("home"), "away": pens.get("away")} if has_pens else None
        ),
    }


app = FastAPI(
    title="football_predictor web adapter",
    description=(
        "Read-only JSON view over the existing Elo engine. Publicly readable "
        "by design: every route is GET-only, so nothing here can modify ratings "
        "or any other data. Secrets stay in server-side environment variables."
    ),
    version="1.2.0",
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
    prov = load_provenance()
    teams = sorted(
        ({"team": t, "rating": r, **_team_detail(t, prov)} for t, r in data.items()),
        key=lambda x: x["rating"],
        reverse=True,
    )
    return {
        "count": len(teams),
        "teams": teams,
        "min": min((t["rating"] for t in teams), default=None),
        "max": max((t["rating"] for t in teams), default=None),
        "default_rating": DEFAULT_RATING,
        "provisional_count": sum(1 for t in teams if t["provisional"]),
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
    prov = load_provenance()
    # Ratings are stored under one canonical spelling. Resolve on the key and
    # keep the caller's text for display, so both "TSG Hoffenheim" and
    # "TSG 1899 Hoffenheim" find the same rating instead of the 1500 default.
    home_key, away_key = canonical(home), canonical(away)
    home_rating = get_rating(data, home_key)
    away_rating = get_rating(data, away_key)
    probs = match_probabilities(home_rating, away_rating)

    return {
        "home_team": home,
        "away_team": away,
        "home_rating": round(home_rating, 1),
        "away_rating": round(away_rating, 1),
        "rating_gap": round(home_rating - away_rating, 1),
        "home_is_unrated": home_key not in data,
        "away_is_unrated": away_key not in data,
        # How much history each rating rests on. A provisional flag means the
        # rating is thin and the probabilities should be read as rough.
        "home_matches_played": _team_detail(home_key, prov)["matches_played"],
        "away_matches_played": _team_detail(away_key, prov)["matches_played"],
        "home_provisional": _team_detail(home_key, prov)["provisional"],
        "away_provisional": _team_detail(away_key, prov)["provisional"],
        "probabilities": probs,
        "lean": _lean(probs, home, away),
    }


@app.get("/api/matches")
def matches(
    competition: Competition = Query(
        Competition(DEFAULT_COMPETITION),
        description="One of PL, PD, BL1, SA, FL1, CL.",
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
    prov = load_provenance()
    out = []
    for m in raw:
        home_team, away_team = get_team_names(m)
        result = parse_result(m)
        # Display the upstream spelling, resolve the rating on the canonical one.
        home_key, away_key = canonical(home_team), canonical(away_team)
        home_rating = get_rating(data, home_key)
        away_rating = get_rating(data, away_key)
        home_detail = _team_detail(home_key, prov)
        away_detail = _team_detail(away_key, prov)
        probs = match_probabilities(home_rating, away_rating)
        out.append(
            {
                "home_team": home_team,
                "away_team": away_team,
                "home_rating": round(home_rating, 1),
                "away_rating": round(away_rating, 1),
                "home_matches_played": home_detail["matches_played"],
                "away_matches_played": away_detail["matches_played"],
                "home_provisional": home_detail["provisional"],
                "away_provisional": away_detail["provisional"],
                "utc_date": m.get("utcDate"),
                "status": m.get("status"),
                "result": result,          # None until the match is finished
                "stage": m.get("stage"),
                "stage_label": _stage_label(m.get("stage")),
                "group": m.get("group"),
                "matchday": m.get("matchday"),
                "score": _score_detail(m),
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
