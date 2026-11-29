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
import time
import sys
from datetime import datetime, timezone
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
from banker_selection import Candidate  # noqa: E402
from banker_service import build_payload  # noqa: E402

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

# Published Banker Of The Day records. Written only by the CLI, never by
# the web app, so the public site stays read-only.
BANKER_HISTORY_PATH = BASE_DIR / "data" / "banker_history.json"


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

#: Statuses meaning a fixture has not kicked off yet. Anything else is
#: excluded so a started or finished match can never enter a daily Banker.
_UPCOMING_STATUSES = {"SCHEDULED", "TIMED"}

#: Competitions the daily Banker evaluates when the caller names none. The
#: directive asks for the day's fixtures across supported competitions, not the
#: first one that happens to be selected.
_BANKER_COMPETITIONS = ("PL", "PD", "BL1", "SA", "FL1", "CL")

#: football-data.org's free tier allows 10 requests a minute. One Banker call
#: asks six competitions, so a short cache keeps a page refresh from spending
#: the minute's allowance and turning a real answer into a rate-limit error.
_FIXTURE_CACHE_TTL = 60.0
_fixture_cache: dict = {}


def _clear_fixture_cache() -> None:
    """Drop cached fixtures. Tests call this; the app never needs to."""
    _fixture_cache.clear()


def _cached_matches(key: str, competition: str, day: str) -> list:
    """One day's fixtures for one competition, cached for a minute."""
    now = time.monotonic()
    entry = _fixture_cache.get((competition, day))
    if entry is not None and now - entry[0] < _FIXTURE_CACHE_TTL:
        return entry[1]
    matches = fetch_matches(key, competition, date_from=day, date_to=day)
    _fixture_cache[(competition, day)] = (now, matches)
    return matches


@app.get("/api/banker")
def banker(
    competition: Competition | None = Query(
        None,
        description="Narrow the Banker to one competition. Omit to evaluate "
                    "every supported competition.",
    ),
    date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
):
    """Today's Banker Of The Day, or an explicit reason there is none.

    Read-only, and deliberately conservative. No odds provider is connected, so
    `quotes_by_fixture` is always empty: a model-qualified accumulator reports
    as awaiting verified odds rather than being dressed up as publishable.

    Every supported competition is evaluated unless the caller narrows the
    query. A competition that fails upstream is counted and skipped, so one
    rate-limited league cannot blank the whole card.
    """
    day = date or datetime.now(timezone.utc).date().isoformat()

    key = _api_key()
    if key is None:
        return build_payload(
            BANKER_HISTORY_PATH, day,
            candidates_error="football-data.org API key is not configured",
            quotes_by_fixture={}, competitions_checked=0, competitions_failed=0,
        )

    wanted = [competition.value] if competition else list(_BANKER_COMPETITIONS)
    ratings = load_ratings()
    candidates = []
    failures = []

    for code in wanted:
        try:
            raw = _cached_matches(key, code, day)
        except Exception as exc:  # network / auth / rate limit from the client
            failures.append(f"{code}: {_redact(str(exc))[:120]}")
            continue
        for match in raw:
            if match.get("status") not in _UPCOMING_STATUSES:
                continue
            home_team, away_team = get_team_names(match)
            probs = match_probabilities(
                get_rating(ratings, home_team), get_rating(ratings, away_team)
            )
            # get_rating() falls back to the default silently, so membership is
            # read directly from the same mapping it consults. That marks a
            # prediction as provisional without touching storage.py.
            candidates.append(
                Candidate(
                    fixture_id=str(match.get("id")),
                    home_team=home_team,
                    away_team=away_team,
                    competition=code,
                    kickoff_utc=match.get("utcDate"),
                    probabilities=probs,
                    home_rated=home_team in ratings,
                    away_rated=away_team in ratings,
                )
            )

    # Only when nothing at all came back do the failures describe the day. If
    # some fixtures arrived, they are evaluated and the failures are reported
    # as a count alongside them.
    error = None
    if not candidates and failures:
        error = "football-data.org unavailable: " + "; ".join(failures[:3])

    return build_payload(
        BANKER_HISTORY_PATH,
        day,
        candidates=candidates,
        candidates_error=error,
        quotes_by_fixture={},
        competitions_checked=len(wanted) - len(failures),
        competitions_failed=len(failures),
    )


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")


if __name__ == "__main__":
    import uvicorn

    # Local-only by default. Binding elsewhere would expose an unauthenticated
    # read-only API, which this project deliberately does not do.
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))
