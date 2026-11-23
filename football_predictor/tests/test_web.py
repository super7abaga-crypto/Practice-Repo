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


@pytest.fixture(scope="module")
def client():
    # import after sys.path is set so `serve` can import the engine modules
    import serve

    return TestClient(serve.app)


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
        assert set(team) == {"team", "rating"}
        assert isinstance(team["rating"], (int, float))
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


@pytest.mark.parametrize("code", ["PL", "PD", "BL1", "SA", "FL1"])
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


def test_auth_blocks_every_route_without_credentials(client, monkeypatch):
    monkeypatch.setenv("PREVIEW_USER", "reviewer")
    monkeypatch.setenv("PREVIEW_PASS", "s3cret-pass")
    for path in PROTECTED:
        r = client.get(path)
        assert r.status_code == 401, f"{path} was not protected"
        assert "basic" in r.headers.get("www-authenticate", "").lower()
        assert "s3cret-pass" not in r.text


def test_auth_allows_every_route_with_correct_credentials(client, monkeypatch):
    monkeypatch.setenv("PREVIEW_USER", "reviewer")
    monkeypatch.setenv("PREVIEW_PASS", "s3cret-pass")
    headers = {"Authorization": _basic("reviewer", "s3cret-pass")}
    for path in PROTECTED:
        r = client.get(path, headers=headers)
        assert r.status_code == 200, f"{path} rejected valid credentials"


def test_auth_rejects_wrong_password_and_wrong_user(client, monkeypatch):
    monkeypatch.setenv("PREVIEW_USER", "reviewer")
    monkeypatch.setenv("PREVIEW_PASS", "s3cret-pass")
    for user, pw in [("reviewer", "wrong"), ("intruder", "s3cret-pass"), ("", "")]:
        r = client.get("/api/ratings", headers={"Authorization": _basic(user, pw)})
        assert r.status_code == 401


def test_credentials_never_appear_in_any_response(client, monkeypatch):
    monkeypatch.setenv("PREVIEW_USER", "reviewer")
    monkeypatch.setenv("PREVIEW_PASS", "s3cret-pass")
    headers = {"Authorization": _basic("reviewer", "s3cret-pass")}
    for path in PROTECTED + ["/api/predict?home=A&away=B"]:
        r = client.get(path, headers=headers)
        blob = r.text + str(dict(r.headers))
        assert "s3cret-pass" not in blob, f"password leaked in {path}"
        assert _b64.b64encode(b"reviewer:s3cret-pass").decode() not in blob


def test_local_mode_needs_no_credentials(client, monkeypatch):
    monkeypatch.delenv("PREVIEW_USER", raising=False)
    monkeypatch.delenv("PREVIEW_PASS", raising=False)
    assert client.get("/api/health").status_code == 200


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


def test_enforce_auth_fails_closed_without_credentials():
    r = _run("import serve", {"PREVIEW_ENFORCE_AUTH": "1"})
    assert r.returncode != 0, "started unauthenticated despite ENFORCE_AUTH=1"
    assert "Refusing to start" in (r.stderr + r.stdout)


def test_enforce_auth_starts_when_credentials_present():
    r = _run("import serve; print('started')",
             {"PREVIEW_ENFORCE_AUTH": "1", "PREVIEW_USER": "u", "PREVIEW_PASS": "p"})
    assert r.returncode == 0, r.stderr
    assert "started" in r.stdout


# ==========================================================================
# Round 3: dependency completeness (this caught a real deploy failure)
# ==========================================================================

import ast as _ast


def test_requirements_web_covers_every_runtime_import():
    """Every third-party module the served code imports must be declared.

    A missing 'requests' here crashed the first Render deploy: the build
    succeeded, then the app died on import. This keeps that from recurring.
    """
    local = {"serve", "elo", "storage", "live_data", "main"}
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
