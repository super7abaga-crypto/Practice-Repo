# Ratings rebuild — Phase 1

Replaces the 18-club Bundesliga-only snapshot with a single-source rebuild
covering 190 clubs, so Champions League fixtures stop defaulting to identical
probabilities.

The Elo engine is **unchanged**: `elo.py`, `storage.py`, `live_data.py` and
`main.py` are byte-identical to `main`. Only the *inputs* change.

## Architecture

One source (football-data.org), one timeline, one replay:

1. Fetch `PL, PD, BL1, SA, FL1, CL, DED, PPL` for 2024/25, 2025/26, 2026/27.
2. Keep finished matches only; apply the club alias map.
3. Merge every competition and sort globally by kickoff time.
4. Replay through `elo.update_ratings()` — predict-then-update, in order.
5. Emit `data/ratings_snapshot.json` and `data/ratings_provenance.json`.

Rebuild with `python3 tools/build_ratings.py --cache-dir .cache/ratings`.

## Snapshot comparison

Measured by `tools/compare_snapshots.py`, current-season fixtures:

| Comp | Fixtures | Changed | Material (≥2pp) | Mean max Δ | Max Δ | Identical triple before → after |
| --- | --- | --- | --- | --- | --- | --- |
| PL | 380 | 380 | 349 | 0.155 | 0.526 | 380 → 0 |
| PD | 380 | 380 | 325 | 0.158 | 0.506 | 380 → 0 |
| BL1 | 306 | 304 | 263 | 0.081 | 0.260 | 16 → 0 |
| SA | 380 | 380 | 366 | 0.205 | 0.506 | 380 → 0 |
| FL1 | 306 | 306 | 283 | 0.150 | 0.529 | 306 → 0 |
| CL | 144 | 144 | 137 | 0.185 | 0.493 | 112 → 0 |

The `40.7 / 25.0 / 34.3` signature (both teams at the 1500 default) drops from
1,558 fixtures to zero.

**This table measures display change, not accuracy.** Accuracy is below.

## Historical evaluation

Walk-forward, no leakage: each fixture is predicted from ratings built only
from earlier kickoffs, then the result is applied. 8,427 finished matches
loaded; 2,560 predictions evaluated over 2025/26 + 2026/27; 620 in the clean
2026/27 subset where the old snapshot also has no advantage.

| Model | Log loss | Brier | Accuracy |
| --- | --- | --- | --- |
| Rebuilt (walk-forward) | **0.9589** | **0.5642** | **0.547** |
| Previous snapshot | 1.0535 | 0.6334 | 0.469 |
| Naive base-rate reference | 1.0647 | 0.6437 | 0.452 |

The previous snapshot was barely better than always guessing historical
outcome frequencies. The rebuild is clearly better, though ~0.96 log loss is
ordinary rather than exceptional.

By competition (clean 2026/27 subset): the rebuild wins all six. The margin is
largest in SA (0.857 vs 1.044) and CL (0.880 vs 1.015), and smallest in BL1
(1.011 vs 1.015) — expected, since the old snapshot was built from Bundesliga
results.

## Known limitation: away-win calibration bias

Documented, **not fixed** — correcting it would change prediction mathematics,
which is out of scope.

On 2026/27 (n = 620), expected calibration error by outcome:

| Outcome | ECE | Note |
| --- | --- | --- |
| Home win | 0.045 | Under-predicts strong favourites |
| Draw | 0.035 | Best calibrated; slightly low |
| Away win | **0.071** | **Systematically over-predicted** |

Away-win examples: predicted 0.26 vs observed 0.18; predicted 0.34 vs observed
0.28. Possible causes are an under-weighted home advantage or small-sample
noise at n=620. Treat away-win probabilities as optimistic until this is
investigated properly.

## Season window

2023/24 is available and was tested as an extra warm-up season:

```
warm-up from 2023/24: logloss 1.0131  brier 0.5968
warm-up from 2024/25: logloss 1.0119  brier 0.5975
```

No measurable gain, so Phase 1 uses three seasons.

## Provisional ratings

A rating built from fewer than **10** finished matches is flagged
`provisional` in `/api/ratings` and `/api/predict`, and labelled in the UI.
5 of the 36 Champions League clubs are provisional (4 matches each:
Fenerbahçe, LASK Linz, PAE AEK, Sabah FK, Viking FK). An unknown club is
always reported as provisional — absence of evidence is never presented as
confidence.

## Licensing review

From football-data.org's General Terms and Conditions (last updated 2018-06-01):

- **§7.1 Attribution is mandatory**: *"Football data provided by the
  Football-Data.org API"* in a visible location. Implemented in the site
  footer. It was **missing before this change**.
- **§6 Credentials** must not be stored in public repositories. The key lives
  only in Render environment variables.
- **§2.3** the key applies to a single application/domain.
- **§3** fair use — the rebuild is ~32 requests.

**The terms are silent** on caching derived ratings, publishing predictions
and redistributing match data. Searched for `cache`, `stor`, `redistribut`,
`reproduce`, `derivat`, `commercial`, `resell`, `scrap`: no matches.

**Silence is not permission.** Storing derived ratings is defensible — we
publish model output, not a mirror of their feed, and we carry the required
attribution — but this has not been granted in writing. Outstanding action:
request written confirmation from football-data.org before treating derived
ratings as permanently licensed, and revisit if the site becomes commercial.

## Rollback

The previous snapshot is committed at
`data/ratings_snapshot.bundesliga-2025-26.json`.

```bash
cp data/ratings_snapshot.bundesliga-2025-26.json data/ratings_snapshot.json
```

or `git revert` the snapshot commit. The service has no disk, so a restart
re-seeds from the committed file — rollback needs no migration and is
effective on the next boot.
