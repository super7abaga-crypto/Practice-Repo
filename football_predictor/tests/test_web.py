"""
API contract tests for the web adapter.

These cover the layer the frontend actually depends on: the shape of every
JSON response. If a field the UI reads ever changes, these fail before the
browser does.

Run:
    pytest -q
"""

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))


def test_health_shape(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert isinstance(body["ratings_count"], int)
    assert isinstance(body["api_key_configured"], bool)
    for key in ("home_advantage", "k_factor", "default_rating"):
        assert key in body["engine"]


def test_ratings_shape(client):
    r = client.get("/api/ratings")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == len(body["teams"])
    for team in body["teams"]:
        # Provenance fields are additive: every team still carries team+rating,
        # and now also says how much history the rating rests on.
        assert {"team", "rating", "matches_played", "provisional"} <= set(team)
        assert isinstance(team["rating"], (int, float))
        assert isinstance(team["provisional"], bool)
        assert team["matches_played"] is None or isinstance(team["matches_played"], int)
    # sorted highest first
    values = [t["rating"] for t in body["teams"]]
    assert values == sorted(values, reverse=True)


def test_predict_returns_probabilities_that_sum_to_one(client):
    r = client.get("/api/predict", params={"home": "Arsenal", "away": "Chelsea"})
    assert r.status_code == 200
    body = r.json()

    probs = body["probabilities"]
    assert set(probs) == {"home_win", "draw", "away_win"}
    assert abs(sum(probs.values()) - 1.0) < 1e-6
    assert all(0.0 <= v <= 1.0 for v in probs.values())

    # lean must point at whichever outcome is actually highest
    best = max(probs, key=probs.get)
    assert body["lean"]["outcome"] == best
    assert body["lean"]["probability"] == probs[best]


def test_predict_marks_unrated_teams(client):
    body = client.get(
        "/api/predict", params={"home": "Nowhere United", "away": "Nobody FC"}
    ).json()
    assert body["home_is_unrated"] is True
    assert body["away_is_unrated"] is True
    # unrated teams are scored at the engine's default, not invented values
    assert body["home_rating"] == body["away_rating"]


def test_predict_rejects_same_team(client):
    r = client.get("/api/predict", params={"home": "Arsenal", "away": "arsenal"})
    assert r.status_code == 400


def test_predict_requires_both_teams(client):
    assert client.get("/api/predict", params={"home": "Arsenal"}).status_code == 422


def test_matches_without_key_reports_configuration_state(client, monkeypatch):
    monkeypatch.delenv("FOOTBALL_DATA_API_KEY", raising=False)
    r = client.get("/api/matches", params={"competition": "PL"})
    assert r.status_code == 503
    detail = r.json()["detail"]
    assert detail["code"] == "api_key_missing"
    assert "FOOTBALL_DATA_API_KEY" in detail["how"]


def test_index_is_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "MatchLab" in r.text


def test_static_assets_are_served(client):
    for path in ("/styles.css", "/app.js"):
        assert client.get(path).status_code == 200


# ==========================================================================
# Round 2 remediation tests
# ==========================================================================

import subprocess  # noqa: E402

import storage  # noqa: E402


def test_importing_adapter_does_not_change_working_directory(tmp_path):
    """Regression: serve.py used to call os.chdir() at import time.

    Importing the module must leave the caller's cwd exactly as it was, no
    matter where the import happens from.
    """
    script = (
        "import os, sys;"
        f"sys.path.insert(0, {str(BASE)!r});"
        "before = os.getcwd();"
        "import serve;"
        "after = os.getcwd();"
        "print('SAME' if before == after else f'CHANGED {before} -> {after}')"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "SAME"


def test_adapter_reads_ratings_next_to_itself(tmp_path):
    """The absolute ratings path must point at football_predictor/ratings.json."""
    import serve

    assert Path(serve.storage.RATINGS_FILE) == BASE / "ratings.json"
    assert Path(serve.RATINGS_PATH).is_absolute()


def test_missing_ratings_file_yields_empty_state(client, monkeypatch):
    """No ratings.json is a valid state, not a crash."""
    monkeypatch.setattr(storage, "RATINGS_FILE", str(BASE / "does-not-exist.json"))

    body = client.get("/api/ratings").json()
    assert body["count"] == 0
    assert body["teams"] == []
    assert body["min"] is None and body["max"] is None
    assert client.get("/api/health").json()["ratings_count"] == 0

    # prediction still works, using the engine's default rating
    pred = client.get("/api/predict", params={"home": "A", "away": "B"}).json()
    assert pred["home_rating"] == storage.DEFAULT_RATING
    assert pred["home_is_unrated"] is True


@pytest.mark.parametrize("code", ["PL", "PD", "BL1", "SA", "FL1", "CL"])
def test_supported_competition_codes_are_accepted(client, monkeypatch, code):
    monkeypatch.setenv("FOOTBALL_DATA_API_KEY", "test-key-not-real")

    import serve

    calls = []

    def fake_fetch(key, competition, date_from=None, date_to=None):
        calls.append(competition)
        return []

    monkeypatch.setattr(serve, "fetch_matches", fake_fetch)

    r = client.get("/api/matches", params={"competition": code})
    assert r.status_code == 200
    assert r.json()["competition"] == code
    assert calls == [code]          # exactly one upstream call, with this code


@pytest.mark.parametrize("bad", ["XX", "pl", "ZZZ", "EPL", "1234", "P"])
def test_invalid_competition_codes_rejected_without_upstream_call(
    client, monkeypatch, bad
):
    """422, and the upstream client must never be touched."""
    monkeypatch.setenv("FOOTBALL_DATA_API_KEY", "test-key-not-real")

    import serve

    calls = []

    def fake_fetch(*args, **kwargs):
        calls.append(args)
        return []

    monkeypatch.setattr(serve, "fetch_matches", fake_fetch)

    r = client.get("/api/matches", params={"competition": bad})
    assert r.status_code == 422
    assert calls == []              # no upstream request for an invalid code


def test_upstream_fixture_service_unavailable(client, monkeypatch):
    monkeypatch.setenv("FOOTBALL_DATA_API_KEY", "test-key-not-real")

    import serve

    def boom(*args, **kwargs):
        raise ConnectionError("football-data.org is unreachable")

    monkeypatch.setattr(serve, "fetch_matches", boom)

    r = client.get("/api/matches", params={"competition": "PL"})
    assert r.status_code == 502
    detail = r.json()["detail"]
    assert detail["code"] == "upstream_error"
    assert "unreachable" in detail["message"]


def test_api_key_is_never_returned(client, monkeypatch):
    """The key may only travel outbound as a header, never in a response body."""
    secret = "SUPER-SECRET-KEY-abc123"
    monkeypatch.setenv("FOOTBALL_DATA_API_KEY", secret)

    import serve

    monkeypatch.setattr(serve, "fetch_matches", lambda *a, **k: [])

    bodies = [
        client.get("/api/health").text,
        client.get("/api/ratings").text,
        client.get("/api/predict", params={"home": "A", "away": "B"}).text,
        client.get("/api/matches", params={"competition": "PL"}).text,
        client.get("/").text,
        client.get("/app.js").text,
    ]
    for body in bodies:
        assert secret not in body


def test_error_message_redacts_api_key(client, monkeypatch):
    """If a client library ever echoes the key in an exception, strip it."""
    secret = "LEAKY-KEY-xyz789"
    monkeypatch.setenv("FOOTBALL_DATA_API_KEY", secret)

    import serve

    def leaky(*args, **kwargs):
        raise RuntimeError(f"401 for token {secret}")

    monkeypatch.setattr(serve, "fetch_matches", leaky)

    body = client.get("/api/matches", params={"competition": "PL"}).text
    assert secret not in body
    assert "***" in body


def test_cli_commands_still_operate():
    """The CLI must keep working exactly as before the web layer existed."""
    env = dict(os.environ)
    env.pop("FOOTBALL_DATA_API_KEY", None)

    ratings = subprocess.run(
        [sys.executable, "main.py", "ratings"],
        cwd=BASE, capture_output=True, text=True, env=env,
    )
    assert ratings.returncode == 0, ratings.stderr

    predict = subprocess.run(
        [sys.executable, "main.py", "predict", "Arsenal", "Chelsea"],
        cwd=BASE, capture_output=True, text=True, env=env,
    )
    assert predict.returncode == 0, predict.stderr
    assert "win" in predict.stdout.lower()

    help_out = subprocess.run(
        [sys.executable, "main.py", "--help"],
        cwd=BASE, capture_output=True, text=True, env=env,
    )
    assert help_out.returncode == 0
    for command in ("predict", "record", "ratings", "sync", "backfill", "upcoming"):
        assert command in help_out.stdout


# ==========================================================================
# Round 3: authentication
# ==========================================================================

import base64 as _b64


def _basic(user, password):
    return "Basic " + _b64.b64encode(f"{user}:{password}".encode()).decode()


PROTECTED = ["/", "/styles.css", "/app.js", "/api/health", "/api/ratings"]












# ==========================================================================
# Round 3: deployment storage (import-time behaviour, so subprocesses)
# ==========================================================================

import json as _json
import subprocess as _sp


def _run(code, extra_env):
    env = {k: v for k, v in os.environ.items()
           if k not in ("PREVIEW_USER", "PREVIEW_PASS", "RATINGS_FILE",
                        "PREVIEW_SEED", "PREVIEW_ENFORCE_AUTH")}
    env.update(extra_env)
    return _sp.run([sys.executable, "-c", code], cwd=str(BASE), env=env,
                   capture_output=True, text=True, timeout=120)


def test_ratings_file_env_override_is_respected(tmp_path):
    target = tmp_path / "custom_ratings.json"
    target.write_text(_json.dumps({"Custom FC": 1620}))
    code = ("import json, serve;"
            "print(json.dumps({'path': serve.storage.RATINGS_FILE,"
            "'teams': serve.load_ratings()}))")
    r = _run(code, {"RATINGS_FILE": str(target)})
    assert r.returncode == 0, r.stderr
    out = _json.loads(r.stdout.strip().splitlines()[-1])
    assert out["path"] == str(target)
    assert out["teams"] == {"Custom FC": 1620}


def test_seeds_from_snapshot_when_ratings_file_is_absent(tmp_path):
    target = tmp_path / "fresh" / "ratings.json"
    assert not target.exists()
    code = "import json, serve; print(json.dumps({'seeded': serve.SEEDED_ON_BOOT," \
           "'count': len(serve.load_ratings())}))"
    r = _run(code, {"RATINGS_FILE": str(target)})
    assert r.returncode == 0, r.stderr
    out = _json.loads(r.stdout.strip().splitlines()[-1])
    assert target.exists(), "snapshot was not copied into place"
    assert out["seeded"] is True
    assert out["count"] > 0


def test_seeding_can_be_disabled(tmp_path):
    target = tmp_path / "unseeded" / "ratings.json"
    code = "import json, serve; print(json.dumps({'count': len(serve.load_ratings())}))"
    r = _run(code, {"RATINGS_FILE": str(target), "PREVIEW_SEED": "0"})
    assert r.returncode == 0, r.stderr
    assert _json.loads(r.stdout.strip().splitlines()[-1])["count"] == 0
    assert not target.exists()






# ==========================================================================
# Round 3: dependency completeness (this caught a real deploy failure)
# ==========================================================================

import ast as _ast


def test_requirements_web_covers_every_runtime_import():
    """Every third-party module the served code imports must be declared.

    A missing 'requests' here crashed the first Render deploy: the build
    succeeded, then the app died on import. This keeps that from recurring.
    """
    local = {"serve", "elo", "storage", "live_data", "main", "team_names"}
    stdlib = set(sys.stdlib_module_names)
    found = set()
    for name in ("serve.py", "elo.py", "storage.py", "live_data.py"):
        tree = _ast.parse((BASE / name).read_text())
        for node in _ast.walk(tree):
            if isinstance(node, _ast.Import):
                for alias in node.names:
                    found.add(alias.name.split(".")[0])
            elif isinstance(node, _ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module.split(".")[0])
    third_party = {m for m in found if m not in stdlib and m not in local}
    declared = (BASE / "requirements-web.txt").read_text().lower()
    missing = sorted(m for m in third_party if m.lower() not in declared)
    assert not missing, f"requirements-web.txt is missing: {missing}"


# ==========================================================================
# Public access (authentication removed at CEO direction, 24 Nov 2026)
# ==========================================================================

PUBLIC_ROUTES = [
    "/",
    "/styles.css",
    "/app.js",
    "/api/health",
    "/api/ratings",
    "/api/predict?home=Arsenal&away=Chelsea",
    "/api/matches?competition=PL",
]


def test_every_route_is_readable_without_credentials(client):
    """No Basic Auth anywhere: a plain request must never be challenged."""
    for route in PUBLIC_ROUTES:
        r = client.get(route)
        assert r.status_code != 401, f"{route} still demands credentials"
        assert "www-authenticate" not in {k.lower() for k in r.headers}, (
            f"{route} still sends a WWW-Authenticate challenge"
        )


def test_homepage_and_assets_serve_to_anonymous_visitors(client):
    for route in ("/", "/styles.css", "/app.js"):
        r = client.get(route)
        assert r.status_code == 200, f"{route} -> {r.status_code}"
        assert r.content, f"{route} returned an empty body"


def test_no_authentication_machinery_remains():
    """Guards against a reviewer login being reintroduced by accident."""
    import inspect

    import serve

    src = inspect.getsource(serve)
    for token in ("PREVIEW_USER", "PREVIEW_PASS", "PREVIEW_ENFORCE_AUTH",
                  "require_basic_auth", "WWW-Authenticate"):
        assert token not in src, f"{token} is back in serve.py"


def test_api_is_read_only_no_write_endpoints():
    """Publicly readable is acceptable only because nothing can be written."""
    import serve
    from fastapi.routing import APIRoute

    allowed = {"GET", "HEAD"}
    offenders = []
    for route in serve.app.routes:
        if isinstance(route, APIRoute):
            extra = set(route.methods) - allowed
            if extra:
                offenders.append((route.path, sorted(extra)))
    assert not offenders, f"write-capable endpoints exist: {offenders}"


# ==========================================================================
# UEFA Champions League (cup competition with stages)
# ==========================================================================


def _raw_match(stage="LEAGUE_STAGE", status="TIMED", matchday=5,
               full=None, duration="REGULAR", penalties=None, winner=None):
    """Build a raw football-data.org match dict, shaped like the real payload."""
    return {
        "utcDate": "2026-11-24T17:45:00Z",
        "status": status,
        "stage": stage,
        "group": None,
        "matchday": matchday,
        "homeTeam": {"name": "Galatasaray SK"},
        "awayTeam": {"name": "Aston Villa FC"},
        "score": {
            "winner": winner,
            "duration": duration,
            "fullTime": {"home": (full[0] if full else None),
                         "away": (full[1] if full else None)},
            "penalties": ({"home": penalties[0], "away": penalties[1]}
                          if penalties else {"home": None, "away": None}),
        },
    }


def _cl_client(client, monkeypatch, matches):
    monkeypatch.setenv("FOOTBALL_DATA_API_KEY", "test-key-not-real")
    import serve
    calls = []

    def fake_fetch(key, competition, date_from=None, date_to=None):
        calls.append(competition)
        return matches

    monkeypatch.setattr(serve, "fetch_matches", fake_fetch)
    return calls


def test_champions_league_is_requested_upstream_as_cl(client, monkeypatch):
    calls = _cl_client(client, monkeypatch, [])
    r = client.get("/api/matches", params={"competition": "CL"})
    assert r.status_code == 200
    assert calls == ["CL"]
    assert r.json()["competition"] == "CL"


def test_champions_league_response_carries_stage_and_score(client, monkeypatch):
    _cl_client(client, monkeypatch, [_raw_match()])
    m = client.get("/api/matches", params={"competition": "CL"}).json()["matches"][0]
    assert m["stage"] == "LEAGUE_STAGE"
    assert m["stage_label"] == "League phase"
    assert m["matchday"] == 5
    assert m["score"]["home"] is None


@pytest.mark.parametrize("stage,label", [
    ("LEAGUE_STAGE", "League phase"),
    ("GROUP_STAGE", "Group stage"),
    ("PLAYOFFS", "Play-offs"),
    ("LAST_16", "Round of 16"),
    ("QUARTER_FINALS", "Quarter-finals"),
    ("SEMI_FINALS", "Semi-finals"),
    ("FINAL", "Final"),
    ("THIRD_PLACE", "Third-place match"),
    ("SOME_FUTURE_ROUND", "Some Future Round"),
])
def test_stage_labels(client, monkeypatch, stage, label):
    _cl_client(client, monkeypatch, [_raw_match(stage=stage)])
    m = client.get("/api/matches", params={"competition": "CL"}).json()["matches"][0]
    assert m["stage_label"] == label


def test_knockout_on_penalties_keeps_engine_semantics(client, monkeypatch):
    """Level after 120 minutes is still a draw for rating purposes.

    The shootout winner is carried separately for display only; parse_result()
    and the Elo path are untouched.
    """
    _cl_client(client, monkeypatch, [_raw_match(
        stage="SEMI_FINALS", status="FINISHED", matchday=None,
        full=(1, 1), duration="PENALTY_SHOOTOUT", penalties=(3, 4),
        winner="AWAY_TEAM")])
    m = client.get("/api/matches", params={"competition": "CL"}).json()["matches"][0]
    assert m["result"] == "draw"
    assert m["score"]["penalties"] == {"home": 3, "away": 4}
    assert m["score"]["winner"] == "AWAY_TEAM"
    assert m["stage_label"] == "Semi-finals"


def test_extra_time_result_is_reported(client, monkeypatch):
    _cl_client(client, monkeypatch, [_raw_match(
        stage="FINAL", status="FINISHED", matchday=None,
        full=(2, 1), duration="EXTRA_TIME", winner="HOME_TEAM")])
    m = client.get("/api/matches", params={"competition": "CL"}).json()["matches"][0]
    assert m["result"] == "home_win"
    assert m["score"]["duration"] == "EXTRA_TIME"
    assert m["score"]["penalties"] is None


def test_champions_league_upstream_failure_returns_502(client, monkeypatch):
    monkeypatch.setenv("FOOTBALL_DATA_API_KEY", "test-key-not-real")
    import serve

    def boom(*a, **k):
        raise RuntimeError("upstream exploded")

    monkeypatch.setattr(serve, "fetch_matches", boom)
    r = client.get("/api/matches", params={"competition": "CL"})
    assert r.status_code == 502
    assert r.json()["detail"]["code"] == "upstream_error"


def test_league_competitions_keep_their_existing_behaviour(client, monkeypatch):
    """Existing leagues must not gain cup staging or lose fields."""
    _cl_client(client, monkeypatch, [_raw_match(
        stage="REGULAR_SEASON", matchday=12, status="FINISHED",
        full=(2, 0), winner="HOME_TEAM")])
    body = client.get("/api/matches", params={"competition": "PL"}).json()
    m = body["matches"][0]
    assert m["stage"] == "REGULAR_SEASON"
    assert m["stage_label"] == "Regular season"
    assert m["result"] == "home_win"
    assert m["probabilities"]["home_win"] > 0
    assert body["count"] == 1 and body["finished"] == 1


# ==========================================================================
# Shootout outcome mapping: never invent a winner
# ==========================================================================

@pytest.mark.parametrize("winner,expected", [
    ("HOME_TEAM", "home_win"),
    ("AWAY_TEAM", "away_win"),
    ("DRAW", None),          # level after 120 minutes, no winner stated
    (None, None),            # missing entirely
    ("BOTH_TEAMS", None),    # unexpected value from upstream
    ("", None),              # empty string
])
def test_shootout_outcome_never_invents_a_winner(client, monkeypatch, winner, expected):
    _cl_client(client, monkeypatch, [_raw_match(
        stage="FINAL", status="FINISHED", full=(1, 1),
        duration="PENALTY_SHOOTOUT", penalties=(3, 4), winner=winner)])
    match = client.get("/api/matches", params={"competition": "CL"}).json()["matches"][0]
    score = match["score"]
    assert score["winner"] == winner          # raw upstream value, untouched
    assert score["outcome"] == expected       # only HOME_TEAM/AWAY_TEAM claim a win
    assert match["result"] == "draw"          # engine semantics preserved


def test_unexpected_winner_never_reports_a_home_win(client, monkeypatch):
    """The specific regression: an unknown winner must not fall through to home."""
    _cl_client(client, monkeypatch, [_raw_match(
        stage="SEMI_FINALS", status="FINISHED", full=(0, 0),
        duration="PENALTY_SHOOTOUT", penalties=(4, 2), winner="SOMETHING_NEW")])
    score = client.get("/api/matches", params={"competition": "CL"}).json()["matches"][0]["score"]
    assert score["outcome"] is None
    assert score["outcome"] != "home_win"
    assert score["penalties"] == {"home": 4, "away": 2}
