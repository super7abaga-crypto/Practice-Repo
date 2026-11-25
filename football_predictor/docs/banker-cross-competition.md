# Banker Of The Day — cross-competition aggregation design

Status: **design only.** Not implemented in Phase C1. No prediction-engine change,
no provider integration.

## Problem

`GET /api/banker` currently evaluates one competition per call, selected by a
`competition` query parameter defaulting to `PL`. A daily accumulator that only
ever looks at the Premier League throws away qualifying selections from the other
five competitions, and asking the browser to fan out six requests would multiply
latency and risk hitting the upstream rate limit from the client side.

## Proposed design

One browser request, six upstream calls, server-side, cached.

```
browser ──1──▶ GET /api/banker
                    │
                    ├── in-process TTL cache (10 min) ── hit ──▶ reuse candidates
                    │
                    └── miss ──▶ fetch_matches × 6 competitions (paced)
                                     │
                                     ├── per-competition failure isolated
                                     ▼
                              candidate pool ──▶ select_legs (unchanged rules)
                                     │
                                     ▼
                              odds gate (no provider: always empty)
                                     │
                                     ▼
                              state + reason payload
```

### 1. Endpoint contract

- `GET /api/banker` with no `competition` parameter evaluates all six: `PL, PD,
  BL1, SA, FL1, CL`.
- `GET /api/banker?competition=BL1` keeps today's behaviour for debugging and for
  the existing tests.
- Response gains two fields: `competitions_evaluated` (list) and `partial`
  (boolean) with `competitions_failed` (list).

### 2. Upstream fetch strategy

- Six calls, one per competition, for the target date.

  > **UNVERIFIED ASSUMPTION.** This design assumes a 10-requests-per-minute
  > ceiling on the football-data.org free tier. That figure comes from the
  > existing `tools/build_ratings.py` comment and from observed 429 behaviour;
  > it has NOT been confirmed against current provider documentation for the
  > actual plan. Before this design is implemented, the real limit must be
  > confirmed from the provider's own documentation for the plan in use, and
  > the pacing below adjusted to it. Six calls per refresh is only safe if the
  > confirmed limit is at least 6 per minute with headroom for the rest of the
  > app.
  >
  > Note: this assumption concerns **football-data.org**, whose free-tier
  > limit remains unconfirmed and whose permission request is unanswered. It is
  > a different provider from The Odds API, whose documented limits (500
  > credits/month on the free plan, 30 calls/second) are covered in
  > `docs/banker-phase-c2-integration.md` and must not be conflated with this
  > figure.
- Requests are paced by a small fixed delay, reusing the existing retry/backoff
  shape already used by the ratings builder (sleep on 429).
- Results are cached in-process, keyed by `(date, competition)`, with a 10-minute
  TTL. A page refresh inside the window costs zero upstream calls.
- A single-flight lock ensures concurrent page loads trigger one fetch, not six.

### 3. Candidate pool

Each fixture becomes a `banker_selection.Candidate` carrying the probabilities the
existing engine already produced:

```
Candidate(fixture_id, home_team, away_team, competition, kickoff_utc, probabilities)
```

The engine is called exactly as `/api/matches` calls it today. No new model, no
recomputation, no change to `elo.py`.

Fixtures are filtered to statuses that have not kicked off (`SCHEDULED`,
`TIMED`), so a started or finished match can never enter a selection.

### 4. Ranking across competitions

Probabilities from the same engine are directly comparable, so a single global
ranking is sound. One caveat is recorded rather than hidden: rating coverage
differs per competition. Clubs outside the ratings snapshot sit at the 1500
default and rarely clear 0.70, so competitions with thinner coverage contribute
fewer candidates. That is a data limitation, not a ranking bias.

### 5. Selection and odds

`select_legs` is unchanged: 1X2 only, threshold 0.70, at most three legs, ranked
by probability, duplicate fixtures collapsed, no forcing. The odds gate is
unchanged and stays empty until a provider is authorised, so a model-qualified
accumulator reports `no_verified_odds` rather than being published.

### 6. Failure isolation

- One competition failing must not empty the day. Failures are collected, the
  remaining competitions are still evaluated, and the payload reports
  `partial: true` with the failed list.
- If every competition fails, the state is `unavailable` with reason
  `fixtures_unavailable`.
- If competitions succeed but yield no fixtures, the state is
  `no_qualified_selection` with reason `no_fixtures`.

### 7. Cost and limits

| Item | Value |
| --- | --- |
| Upstream calls per cache miss | 6 |
| Upstream calls per page load (warm) | 0 |
| Upstream calls per hour (worst case, 10-min TTL) | 36 |
| Free-tier budget | **UNVERIFIED** — assumed 10/minute; must be confirmed against provider docs for the plan in use |

### 8. Explicit non-goals

- No provider integration, no odds retrieval, no stored prices.
- No change to `elo.py`, `storage.py`, `live_data.py`, `main.py` or the snapshot.
- No browser fan-out; the client makes exactly one request.
- No persistent cache: the in-process TTL dies with the worker, which is
  acceptable because it only exists to absorb refresh traffic.
