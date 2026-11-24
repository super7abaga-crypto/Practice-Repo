"""
build_ratings.py — rebuild the ratings snapshot from football-data.org.

One source, one timeline. Every finished match from the configured
competitions and seasons is merged, sorted by kickoff time, and replayed
through the existing Elo engine in that order. The engine itself is
imported and never modified.

Output:
  data/ratings_snapshot.json      {team: rating}  (same shape as before)
  data/ratings_provenance.json    per-club match counts, sources, dates

Usage:
  python3 tools/build_ratings.py --cache-dir .cache/ratings
  python3 tools/build_ratings.py --offline --cache-dir .cache/ratings

The run is deterministic: identical inputs produce an identical snapshot.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from elo import update_ratings                      # noqa: E402  (engine, unmodified)
from live_data import get_team_names, parse_result   # noqa: E402  (integration, unmodified)
from storage import DEFAULT_RATING, get_rating       # noqa: E402

API = "https://api.football-data.org/v4"
COMPETITIONS = ["PL", "PD", "BL1", "SA", "FL1", "CL", "DED", "PPL"]
SEASONS = [2024, 2025, 2026]          # 2024/25, 2025/26, 2026/27 (to date)
PROVISIONAL_THRESHOLD = 10            # fewer finished matches than this -> provisional

# football-data.org spellings -> the names already used in the ratings.
# Without this, one club appears twice and its rating is silently halved.
ALIASES = {
    "TSG 1899 Hoffenheim": "TSG Hoffenheim",
    "FC St. Pauli 1910": "FC St. Pauli",
}


def canonical(name: str) -> str:
    return ALIASES.get(name, name)


def fetch(comp: str, season: int, cache_dir: Path, offline: bool, api_key: str | None) -> list[dict]:
    cached = cache_dir / f"{comp}_{season}.json"
    if cached.exists():
        return json.loads(cached.read_text())["matches"]
    if offline:
        raise SystemExit(f"missing cache file: {cached}")
    if not api_key:
        raise SystemExit("FOOTBALL_DATA_API_KEY is required to fetch")
    req = urllib.request.Request(
        f"{API}/competitions/{comp}/matches?season={season}",
        headers={"X-Auth-Token": api_key},
    )
    for attempt in range(5):
        try:
            payload = json.loads(urllib.request.urlopen(req, timeout=60).read())
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 429:                     # free tier: 10 requests/minute
                time.sleep(30)
                continue
            raise SystemExit(f"{comp} {season}: HTTP {exc.code}")
        except Exception:
            time.sleep(10)
    else:
        raise SystemExit(f"{comp} {season}: gave up after retries")
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps(payload))
    time.sleep(7)
    return payload["matches"]


def collect(cache_dir: Path, offline: bool, api_key: str | None) -> list[dict]:
    rows = []
    for comp in COMPETITIONS:
        for season in SEASONS:
            for match in fetch(comp, season, cache_dir, offline, api_key):
                result = parse_result(match)
                if result is None:                  # not finished yet
                    continue
                home, away = get_team_names(match)
                rows.append({
                    "utc": match["utcDate"],
                    "comp": comp,
                    "season": season,
                    "home": canonical(home),
                    "away": canonical(away),
                    "result": result,
                })
    # Global chronological order. Competition and home team break ties so the
    # replay is reproducible when kickoffs coincide.
    rows.sort(key=lambda r: (r["utc"], r["comp"], r["home"], r["away"]))
    return rows


def replay(rows: list[dict]) -> tuple[dict, dict]:
    ratings: dict[str, float] = {}
    meta: dict[str, dict] = {}
    for row in rows:
        home, away = row["home"], row["away"]
        h = get_rating(ratings, home)
        a = get_rating(ratings, away)
        new_h, new_a = update_ratings(h, a, row["result"])
        ratings[home], ratings[away] = new_h, new_a
        for team in (home, away):
            entry = meta.setdefault(team, {"matches": 0, "competitions": set(), "first": row["utc"], "last": row["utc"]})
            entry["matches"] += 1
            entry["competitions"].add(row["comp"])
            entry["last"] = row["utc"]
    return ratings, meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache-dir", default=".cache/ratings")
    ap.add_argument("--offline", action="store_true", help="use cached responses only")
    ap.add_argument("--out-dir", default=str(BASE_DIR / "data"))
    args = ap.parse_args()

    rows = collect(Path(args.cache_dir), args.offline, os.environ.get("FOOTBALL_DATA_API_KEY"))
    ratings, meta = replay(rows)

    snapshot = {t: round(r, 1) for t, r in sorted(ratings.items())}
    provenance = {
        "generated_from": {
            "source": "football-data.org v4",
            "competitions": COMPETITIONS,
            "seasons": [f"{s}/{str(s + 1)[-2:]}" for s in SEASONS],
            "matches_replayed": len(rows),
            "provisional_threshold": PROVISIONAL_THRESHOLD,
            "aliases": ALIASES,
        },
        "clubs": {
            t: {
                "rating": round(ratings[t], 1),
                "matches": meta[t]["matches"],
                "competitions": sorted(meta[t]["competitions"]),
                "first_match": meta[t]["first"],
                "last_match": meta[t]["last"],
                "provisional": meta[t]["matches"] < PROVISIONAL_THRESHOLD,
            }
            for t in sorted(ratings)
        },
    }

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "ratings_snapshot.json").write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n")
    (out / "ratings_provenance.json").write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")

    prov = sum(1 for c in provenance["clubs"].values() if c["provisional"])
    print(f"matches replayed : {len(rows)}")
    print(f"clubs rated      : {len(snapshot)}  (provisional: {prov})")
    print(f"rating range     : {min(snapshot.values()):.1f} - {max(snapshot.values()):.1f}")
    print(f"written to       : {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
