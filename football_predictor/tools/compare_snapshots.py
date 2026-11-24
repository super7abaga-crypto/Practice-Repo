"""
compare_snapshots.py — quantify the prediction change between two rating sets.

Reads two {team: rating} JSON files and the cached current-season fixtures,
then reports, per competition, how many predictions move and by how much.

This measures *display change*, not accuracy. For accuracy use the
walk-forward evaluation described in docs/ratings-rebuild.md.

Usage:
  python3 tools/compare_snapshots.py \
      --before data/ratings_snapshot.bundesliga-2025-26.json \
      --after  data/ratings_snapshot.json \
      --cache-dir .cache/ratings
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from elo import match_probabilities   # noqa: E402  (engine, unmodified)
from live_data import get_team_names  # noqa: E402
from storage import DEFAULT_RATING, get_rating  # noqa: E402
from team_names import canonical      # noqa: E402  (shared lookup keys)

UI_COMPETITIONS = ["PL", "PD", "BL1", "SA", "FL1", "CL"]
SEASON = 2026
OUTCOMES = ("home_win", "draw", "away_win")


def load(path: Path) -> dict:
    return json.loads(path.read_text())


def probabilities(rating: float, other: float) -> dict:
    return match_probabilities(rating, other)


def compare(before: dict, after: dict, cache_dir: Path) -> list[dict]:
    rows = []
    for comp in UI_COMPETITIONS:
        path = cache_dir / f"{comp}_{SEASON}.json"
        if not path.exists():
            continue
        matches = json.loads(path.read_text())["matches"]
        changed = material = identical_before = identical_after = 0
        deltas = []
        worst = (0.0, "")
        for m in matches:
            home, away = get_team_names(m)
            # Resolve on canonical names: otherwise a club spelled differently
            # by the provider is scored at the 1500 default in both rating sets
            # and its fixtures silently drop out of the comparison.
            hk, ak = canonical(home), canonical(away)
            b = probabilities(get_rating(before, hk), get_rating(before, ak))
            a = probabilities(get_rating(after, hk), get_rating(after, ak))
            d = max(abs(a[o] - b[o]) for o in OUTCOMES)
            deltas.append(d)
            if d >= 0.001:
                changed += 1
            if d >= 0.02:
                material += 1
            if _is_baseline_triple(b):
                identical_before += 1
            if _is_baseline_triple(a):
                identical_after += 1
            if d > worst[0]:
                worst = (d, f"{home} vs {away}")
        rows.append({
            "competition": comp,
            "fixtures": len(matches),
            "changed": changed,
            "material": material,
            "mean_max_delta": sum(deltas) / len(deltas) if deltas else 0.0,
            "max_delta": worst[0],
            "max_delta_fixture": worst[1],
            "identical_triples_before": identical_before,
            "identical_triples_after": identical_after,
        })
    return rows


def _is_baseline_triple(p: dict) -> bool:
    """The 'both teams unrated' signature: 1500 vs 1500 with home advantage."""
    return abs(p["home_win"] - 0.407) < 0.001 and abs(p["draw"] - 0.25) < 0.001


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--cache-dir", default=".cache/ratings")
    args = ap.parse_args()

    rows = compare(load(Path(args.before)), load(Path(args.after)), Path(args.cache_dir))
    print(f"{'comp':5} {'fixtures':>8} {'changed':>8} {'material':>9} {'mean_max_d':>11} {'max_d':>7}  {'identical before->after':>24}")
    for r in rows:
        print(f"{r['competition']:5} {r['fixtures']:>8} {r['changed']:>8} {r['material']:>9} "
              f"{r['mean_max_delta']:>11.3f} {r['max_delta']:>7.3f}  "
              f"{r['identical_triples_before']:>10} -> {r['identical_triples_after']:<10}")
    # Totals are summed from the rows above, never carried over by hand.
    total_f = sum(r["fixtures"] for r in rows)
    total_c = sum(r["changed"] for r in rows)
    total_m = sum(r["material"] for r in rows)
    total_b = sum(r["identical_triples_before"] for r in rows)
    total_a = sum(r["identical_triples_after"] for r in rows)
    print(f"{'TOTAL':5} {total_f:>8} {total_c:>8} {total_m:>9} {'':>11} {'':>7}  "
          f"{total_b:>10} -> {total_a:<10}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
