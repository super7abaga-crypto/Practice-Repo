"""
evaluate_walk_forward.py — leakage-free historical evaluation.

Every fixture is predicted from ratings built ONLY from matches that kicked
off before it. The prediction is recorded first; only then is that fixture's
result applied to the ratings. No fixture can influence its own prediction,
and no later match can reach backwards.

Guards (asserted at runtime, not just documented):
  * each team's last rating update is strictly earlier than the fixture kickoff
  * replaying the data up to (but excluding) a sampled fixture reproduces the
    recorded prediction exactly — proving later results never leaked in

Baselines
  static   : the committed snapshot applied as a fixed prior. For the 2026/27
             subset it predates every evaluated fixture, so it cannot leak.
             On 2025/26 it would leak, which is why that comparison is
             reported separately.
  base rate: the home/draw/away frequencies of the PRE-evaluation period
             (2023/24 + 2024/25), applied as constant probabilities. A model
             that cannot beat this has learned nothing.

Usage:
  python3 tools/evaluate_walk_forward.py --cache-dir .cache/ratings
  python3 tools/evaluate_walk_forward.py --cache-dir .cache/ratings --json out.json
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from elo import match_probabilities, update_ratings  # noqa: E402  (engine, unmodified)
from live_data import get_team_names, parse_result    # noqa: E402
from storage import DEFAULT_RATING, get_rating        # noqa: E402
from team_names import canonical                      # noqa: E402

COMPETITIONS = ["PL", "PD", "BL1", "SA", "FL1", "CL", "DED", "PPL"]
UI_COMPETITIONS = ["PL", "PD", "BL1", "SA", "FL1", "CL"]
SEASONS = [2024, 2025, 2026]
OUTCOMES = ("home_win", "draw", "away_win")


def season_of(utc: str) -> int:
    """European season start year: August-December belongs to that year."""
    year, month = int(utc[:4]), int(utc[5:7])
    return year if month >= 8 else year - 1


def load_matches(cache_dir: Path) -> list[dict]:
    rows = []
    for comp in COMPETITIONS:
        for season in SEASONS:
            path = cache_dir / f"{comp}_{season}.json"
            if not path.exists():
                continue
            for m in json.loads(path.read_text())["matches"]:
                result = parse_result(m)
                if result is None:            # not finished: nothing to score
                    continue
                home, away = get_team_names(m)
                rows.append({
                    "utc": m["utcDate"],
                    "comp": comp,
                    "home": canonical(home),
                    "away": canonical(away),
                    "result": result,
                })
    rows.sort(key=lambda r: (r["utc"], r["comp"], r["home"], r["away"]))
    return rows


def score(probs: dict, actual: str) -> tuple[float, float, bool]:
    y = {k: (1.0 if k == actual else 0.0) for k in OUTCOMES}
    logloss = -math.log(max(probs[actual], 1e-15))
    brier = sum((probs[k] - y[k]) ** 2 for k in OUTCOMES)
    return logloss, brier, (max(probs, key=probs.get) == actual)


def walk_forward(rows, warmup_year=2024, eval_years=(2025, 2026), comps=UI_COMPETITIONS):
    """Predict, record, then update. Order is the whole guarantee."""
    ratings: dict[str, float] = {}
    updated_at: dict[str, str] = {}
    records = []
    for row in rows:
        ssn = season_of(row["utc"])
        if ssn < warmup_year:
            continue
        home, away = row["home"], row["away"]

        # ---- GUARD: nothing at or after kickoff may already be in the ratings
        for team in (home, away):
            last = updated_at.get(team)
            assert last is None or last < row["utc"], (
                f"leakage: {team} was updated at {last}, "
                f"predicting a fixture at {row['utc']}"
            )

        if ssn in eval_years and row["comp"] in comps:
            probs = match_probabilities(get_rating(ratings, home), get_rating(ratings, away))
            logloss, brier, hit = score(probs, row["result"])
            records.append({
                "utc": row["utc"], "comp": row["comp"], "season": ssn,
                "home": home, "away": away, "actual": row["result"],
                "probs": probs, "logloss": logloss, "brier": brier, "hit": hit,
            })

        # ---- update strictly AFTER the prediction is on record
        new_home, new_away = update_ratings(
            get_rating(ratings, home), get_rating(ratings, away), row["result"]
        )
        ratings[home], ratings[away] = new_home, new_away
        updated_at[home] = updated_at[away] = row["utc"]
    return records, ratings


def static_baseline(rows, snapshot: dict, eval_years=(2025, 2026), comps=UI_COMPETITIONS):
    records = []
    for row in rows:
        ssn = season_of(row["utc"])
        if ssn not in eval_years or row["comp"] not in comps:
            continue
        probs = match_probabilities(
            get_rating(snapshot, row["home"]), get_rating(snapshot, row["away"])
        )
        logloss, brier, hit = score(probs, row["result"])
        records.append({
            "utc": row["utc"], "comp": row["comp"], "season": ssn,
            "actual": row["result"], "probs": probs,
            "logloss": logloss, "brier": brier, "hit": hit,
        })
    return records


def base_rate_reference(rows, eval_years=(2025, 2026), comps=UI_COMPETITIONS):
    """Constant probabilities from the pre-evaluation period only."""
    pre = [r for r in rows
           if r["comp"] in comps and season_of(r["utc"]) < min(eval_years)]
    counts = collections.Counter(r["result"] for r in pre)
    total = sum(counts.values())
    if total == 0:
        raise ValueError(
            "no pre-evaluation matches: the base rate needs history before "
            "the first evaluated season, otherwise it would leak"
        )
    probs = {k: counts[k] / total for k in OUTCOMES}
    records = []
    for row in rows:
        ssn = season_of(row["utc"])
        if ssn not in eval_years or row["comp"] not in comps:
            continue
        logloss, brier, hit = score(probs, row["result"])
        records.append({"season": ssn, "comp": row["comp"], "probs": probs,
                        "logloss": logloss, "brier": brier, "hit": hit})
    return records, probs, total


def summarise(records) -> dict | None:
    if not records:
        return None
    n = len(records)
    return {
        "n": n,
        "logloss": sum(r["logloss"] for r in records) / n,
        "brier": sum(r["brier"] for r in records) / n,
        "accuracy": sum(1 for r in records if r["hit"]) / n,
    }


def grouped(records, key) -> dict:
    buckets = collections.defaultdict(list)
    for r in records:
        buckets[r[key]].append(r)
    return {k: summarise(v) for k, v in sorted(buckets.items(), key=lambda kv: str(kv[0]))}


def calibration(records) -> dict:
    """Expected calibration error per outcome, plus the deciles behind it."""
    out = {}
    for outcome in OUTCOMES:
        bins = collections.defaultdict(list)
        for r in records:
            p = r["probs"][outcome]
            bins[min(int(p * 10), 9)].append((p, 1.0 if r["actual"] == outcome else 0.0))
        ece, rows_out = 0.0, []
        for b in sorted(bins):
            vals = bins[b]
            mean_p = sum(v[0] for v in vals) / len(vals)
            mean_o = sum(v[1] for v in vals) / len(vals)
            ece += len(vals) / len(records) * abs(mean_p - mean_o)
            rows_out.append({"bin": f"{b*10}-{b*10+10}", "n": len(vals),
                             "predicted": round(mean_p, 4), "observed": round(mean_o, 4)})
        out[outcome] = {"ece": round(ece, 4), "bins": rows_out}
    return out


def verify_no_leakage(rows, records, warmup_year=2024, sample=25) -> int:
    """Re-derive sampled predictions from a strictly earlier slice of history.

    If a prediction can be reproduced using only matches before its kickoff,
    no later result influenced it. Returns the number of fixtures checked.
    """
    evaluated = {(r["utc"], r["comp"], r["actual"]) for r in records}
    candidates = [r for r in records if (r["utc"], r["comp"], r["actual"]) in evaluated]
    step = max(1, len(candidates) // sample)
    checked = 0
    for record in candidates[::step][:sample]:
        ratings: dict[str, float] = {}
        for row in rows:
            if row["utc"] >= record["utc"]:      # stop before kickoff
                break
            if season_of(row["utc"]) < warmup_year:
                continue
            new_home, new_away = update_ratings(
                get_rating(ratings, row["home"]),
                get_rating(ratings, row["away"]),
                row["result"],
            )
            ratings[row["home"]], ratings[row["away"]] = new_home, new_away
        replay = match_probabilities(
            get_rating(ratings, record["home"]), get_rating(ratings, record["away"])
        )
        for outcome in OUTCOMES:
            assert abs(replay[outcome] - record["probs"][outcome]) < 1e-9, (
                f"prediction for {record['home']} vs {record['away']} at "
                f"{record['utc']} is not reproducible from pre-kickoff data"
            )
        checked += 1
    return checked


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache-dir", default=".cache/ratings")
    ap.add_argument("--snapshot", default=str(BASE_DIR / "data" / "ratings_snapshot.bundesliga-2025-26.json"))
    ap.add_argument("--json", default=None)
    ap.add_argument("--skip-leakage-check", action="store_true")
    args = ap.parse_args()

    rows = load_matches(Path(args.cache_dir))
    wf, _ = walk_forward(rows)
    base = static_baseline(rows, json.loads(Path(args.snapshot).read_text()))
    naive, naive_probs, naive_n = base_rate_reference(rows)

    clean = [r for r in wf if r["season"] == 2026]
    clean_base = [r for r in base if r["season"] == 2026]

    print(f"finished matches loaded : {len(rows)}")
    print(f"evaluated               : {len(wf)}  (clean 2026/27 subset: {len(clean)})")
    print(f"base-rate priors from   : {naive_n} pre-evaluation matches {dict((k, round(v,4)) for k,v in naive_probs.items())}")

    print("\n=== 2026/27, no leakage on either side ===")
    print(f"  {'model':22} {'n':>5} {'logloss':>9} {'brier':>8} {'accuracy':>9}")
    for label, recs in [("rebuilt walk-forward", clean),
                        ("static snapshot", clean_base),
                        ("naive base rate", [r for r in naive if r["season"] == 2026])]:
        s = summarise(recs)
        print(f"  {label:22} {s['n']:>5} {s['logloss']:>9.4f} {s['brier']:>8.4f} {s['accuracy']:>9.3f}")

    print("\n=== by competition (2026/27) ===")
    a, b = grouped(clean, "comp"), grouped(clean_base, "comp")
    print(f"  {'comp':5} {'n':>4} {'rebuilt':>9} {'snapshot':>9} {'delta':>8}")
    for k in sorted(a):
        if k in b:
            print(f"  {k:5} {a[k]['n']:>4} {a[k]['logloss']:>9.4f} {b[k]['logloss']:>9.4f} {a[k]['logloss']-b[k]['logloss']:>+8.4f}")

    print("\n=== by season (rebuilt; snapshot leaks on 2025/26 so it is not scored there) ===")
    for k, v in grouped(wf, "season").items():
        print(f"  {k}/{str(k+1)[-2:]}  n={v['n']:>5}  logloss={v['logloss']:.4f}  brier={v['brier']:.4f}  acc={v['accuracy']:.3f}")

    print("\n=== calibration (2026/27) ===")
    cal = calibration(clean)
    for outcome, data in cal.items():
        print(f"  {outcome:9} ECE={data['ece']:.4f}")

    if not args.skip_leakage_check:
        checked = verify_no_leakage(rows, wf)
        print(f"\nleakage guard           : {checked} sampled predictions reproduced from pre-kickoff data only")

    if args.json:
        Path(args.json).write_text(json.dumps({
            "loaded": len(rows),
            "evaluated": len(wf),
            "clean_2026_27": summarise(clean),
            "static_snapshot_2026_27": summarise(clean_base),
            "naive_base_rate_2026_27": summarise([r for r in naive if r["season"] == 2026]),
            "by_competition": {k: {"rebuilt": a[k], "snapshot": b.get(k)} for k in a},
            "by_season": grouped(wf, "season"),
            "calibration": cal,
        }, indent=2) + "\n")
        print(f"json written            : {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
