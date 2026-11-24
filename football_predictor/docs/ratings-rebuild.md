# Ratings rebuild — Phase 1

Replaces the 18-club Bundesliga-only snapshot with a single-source rebuild
covering 190 clubs, so Champions League fixtures stop defaulting to identical
probabilities.

The Elo engine is **unchanged**: `elo.py`, `storage.py`, `live_data.py` and
`main.py` are byte-identical to `main`. Only the *inputs* change.

## Architecture

One source (football-data.org), one timeline, one replay:

1. Fetch `PL, PD, BL1, SA, FL1, CL, DED, PPL` for 2024/25, 2025/26, 2026/27.
2. Keep finished matches only; apply the canonical club-name map.
3. Merge every competition and sort globally by kickoff time.
4. Replay through `elo.update_ratings()` — predict-then-update, in order.
5. Emit `data/ratings_snapshot.json` and `data/ratings_provenance.json`.

Rebuild with `python3 tools/build_ratings.py --cache-dir .cache/ratings`.

## Canonical club names

`team_names.py` holds the single alias map, used by the builder **and** the
serving layer:

| Provider spelling | Canonical |
| --- | --- |
| `TSG 1899 Hoffenheim` | `TSG Hoffenheim` |
| `FC St. Pauli 1910` | `FC St. Pauli` |

Display always keeps the provider's spelling; only the rating lookup key is
canonicalised. Before this was fixed, `/api/matches` and `/api/predict`
resolved on the raw name, missed, and silently returned the 1500 default — so
those two clubs were scored as unknown teams while a real rating existed.

## Snapshot comparison

From `tools/compare_snapshots.py` (current-season fixtures, canonical lookups):

| Comp | Fixtures | Changed | Material (≥2pp) | Mean max Δ | Max Δ | Identical triple before → after |
| --- | --- | --- | --- | --- | --- | --- |
| PL | 380 | 380 | 349 | 0.155 | 0.526 | 380 → 0 |
| PD | 380 | 380 | 325 | 0.158 | 0.506 | 380 → 0 |
| BL1 | 306 | 304 | 267 | 0.085 | 0.260 | 9 → 0 |
| SA | 380 | 380 | 366 | 0.205 | 0.506 | 380 → 0 |
| FL1 | 306 | 306 | 283 | 0.150 | 0.529 | 306 → 0 |
| CL | 144 | 144 | 137 | 0.185 | 0.493 | 112 → 0 |
| **Total** | **1,896** | **1,894** | **1,727** | | | **1,567 → 0** |

**Correction:** an earlier draft reported 1,558. The six rows always summed to
1,567 once computed rather than carried by hand; the totals above are printed
by the tool, not typed. Two BL1 fixtures remain unchanged because Union Berlin
and Paderborn both moved by ~14.5 points, leaving their rating *gap* — and so
their probabilities — identical to four decimal places.

This table measures **display change, not accuracy**. Accuracy is below.

## Historical evaluation

`tools/evaluate_walk_forward.py` — each fixture is predicted from ratings built
only from earlier kickoffs, the prediction is recorded, and only then is the
result applied.

Runtime guards, not just documentation:

- every team's last rating update must be strictly earlier than the fixture
  kickoff, asserted on every prediction;
- a sample of predictions is re-derived from a strictly earlier slice of
  history and must match to 1e-9, proving no later result leaked backwards.

5,938 finished matches loaded; 2,560 evaluated across 2025/26 + 2026/27;
**620** in the clean 2026/27 subset where the old snapshot also has no advantage.

| Model (2026/27) | Log loss | Brier | Accuracy |
| --- | --- | --- | --- |
| Rebuilt (walk-forward) | **0.9589** | **0.5642** | **0.547** |
| Static snapshot | 1.0538 | 0.6338 | 0.471 |
| Naive base rate | 1.0528 | 0.6362 | 0.469 |

The naive base rate uses the home/draw/away frequencies of the 2024/25 season
(1,939 matches, 0.429/0.239/0.332) as constant probabilities.

The naive baseline and the previous snapshot are effectively indistinguishable
on this sample, and neither dominates the other:

| Metric | Naive base rate | Previous snapshot | Margin |
| --- | --- | --- | --- |
| Log loss (lower is better) | **1.0528** | 1.0538 | naive better by 0.0010 |
| Brier (lower is better) | 0.6362 | **0.6338** | snapshot better by 0.0024 |
| Accuracy (higher is better) | 0.469 | **0.471** | snapshot better by 0.2 pp |

So the naive baseline is marginally better on **log loss only**, while the
previous snapshot is marginally better on **Brier score and accuracy**. The
margins are small enough that neither is a meaningful winner, and it would be
wrong to describe the naive baseline as universally outperforming the previous
snapshot. What is not marginal is the distance between the rebuild
(0.9589 / 0.5642 / 0.547) and both of them.

By competition (2026/27): the rebuild wins all six. Largest gains in SA
(0.857 vs 1.044) and CL (0.880 vs 1.015); smallest in BL1 (1.011 vs 1.018).

## Known limitation: away-win calibration bias

Documented, **not fixed** — correcting it would change prediction mathematics,
which is out of scope.

| Outcome | ECE (2026/27, n=620) | Note |
| --- | --- | --- |
| Home win | 0.045 | Under-predicts strong favourites |
| Draw | 0.035 | Best calibrated; slightly low |
| Away win | **0.071** | **Systematically over-predicted** |

Examples: away win predicted 0.26 vs observed 0.18; 0.34 vs 0.28. Causes may be
an under-weighted home advantage or small-sample noise. Treat away-win
probabilities as optimistic until investigated properly.

## Season window

2023/24 is available and was tested as an extra warm-up season:

```
warm-up from 2023/24: logloss 1.0131  brier 0.5968
warm-up from 2024/25: logloss 1.0119  brier 0.5975
```

No measurable gain, so Phase 1 uses three seasons.

## Provisional ratings

A rating built from fewer than **10** finished matches is flagged `provisional`
in `/api/ratings`, `/api/predict` and `/api/matches`, and labelled in the UI —
in the ratings table and on fixture cards, naming which side is thin.

5 of the 36 Champions League clubs are provisional (4 matches each: Fenerbahçe,
LASK Linz, PAE AEK, Sabah FK, Viking FK). An unknown club is always reported as
provisional: absence of evidence is never presented as confidence.

## Licensing review

See `docs/licensing-request.md`. Summary: attribution (§7.1) is mandatory and
now present; credentials stay out of the repo (§6); one application per key
(§2.3). The terms are **silent** on storing derived ratings and publishing
predictions, which is not permission. A written request is drafted but **has
not been sent** — there is no authorised mail route in this environment — so
permission remains **unconfirmed**.

## Rollback

The previous snapshot is committed at
`data/ratings_snapshot.bundesliga-2025-26.json`.

```bash
cp data/ratings_snapshot.bundesliga-2025-26.json data/ratings_snapshot.json
```

or `git revert` the snapshot commit. The service has no disk, so a restart
re-seeds from the committed file — rollback needs no migration and is
effective on the next boot.
