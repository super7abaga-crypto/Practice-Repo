# Banker Of The Day - Phase C2 provider integration design

**Status: design only. The provider is not connected. No account, key or
credential exists. Nothing in this document is implemented.**

Written after the written licensing approval from The Odds API (25 Nov 2026),
recorded in `docs/banker-provider-approval.md`.

## 1. Shape of the change

One new server-side module, `banker_provider.py`, plus a small wiring change in
`serve.py`. No change to `elo.py`, `storage.py`, `live_data.py`, `main.py`,
`data/ratings_snapshot.json`, the prediction engine, or PR #5.

```
The Odds API  ->  banker_provider.py  ->  Quote objects + attestations
                        |                        |
                   cache, quota,            banker_verification
                   retry, isolation              |
                                                 v
                                       banker_service.build_payload()
                                                 |
                                                 v
                                        public /api/banker payload
                                        (derived data only)
```

The adapter is the only module that knows the provider exists. It holds the key,
performs the HTTP calls, and attests what it verified. Nothing downstream sees a
provider payload.

## 2. Request plan

Per competition, per run, one request:

```
GET https://api.the-odds-api.com/v4/sports/{sport_key}/odds
    ?regions={region}
    &markets=h2h
    &oddsFormat=decimal
    &dateFormat=iso
```

- `h2h` only. No `spreads`, `totals` or `outrights`: 1X2 is the only product rule.
- One region. Adding regions multiplies credit cost linearly for no selection
  benefit, since the selection is by model probability, not by best price.
- Decimal odds requested directly, so no conversion can invent a price.
- Each competition maps to one sport key and is fetched independently.

Six competitions, one region, one market = **6 credits per run**.

## 3. Secret management

- Key lives only in a server-side environment variable (`ODDS_API_KEY`) in the
  Render service environment. Never in the repo, never in `.env` committed,
  never in frontend JS/HTML, never in browser storage.
- The adapter sends the key in the **`x-api-key` header**, which the provider
  documents "for extra privacy". This keeps the key out of URLs, out of proxy
  logs and out of any traceback that prints a URL.
- The key is read once at call time, never stored on a module-level constant
  that could be dumped, and never included in an exception message.
- Existing `_redact` handling in `serve.py` covers URL/query leakage in errors.
- No endpoint accepts a key from a caller. There is no key input anywhere.

## 4. What may leave the building

The public `/api/banker` payload keeps its current shape. Phase C2 adds no raw
provider structure. Specifically:

- no `bookmakers` array, no `sport_key`, no provider response passthrough;
- no endpoint that serves arbitrary odds on request;
- derived model probabilities and MatchLab explanations as today;
- **Public API disclosure of individual bookmaker prices has not been explicitly
  confirmed by the provider. Written clarification is required before
  implementation.** This is an open question, not a provider prohibition:
  website display is approved in writing, and public API distribution is approved
  for MatchLab-derived data, but the current public client renders the price from
  that same JSON endpoint. Options and a drafted, unsent question are in
  `docs/banker-public-api-contract.md`. Do not resolve it by assumption.

Enforced by `tests/test_banker_leakage.py`, which pins the top-level key
allowlist, rejects raw-odds markers anywhere in the payload, and proves an
environment credential never appears in any public response.

## 5. Caching and single-flight

- **TTL cache** keyed by `(sport_key, market, region, date)`. One fetch serves
  every request in the window. A daily publication does not need per-visitor
  freshness.
- **Single-flight**: a per-key `asyncio.Lock` (or an equivalent in-flight map) so
  ten concurrent visitors cause one upstream call, not ten.
- **Negative caching**: a failed fetch is cached briefly (e.g. 60s) so a broken
  competition is not retried on every page load.
- **In-memory only.** `storage.py` must not be modified, and the free Render
  tier has no persistent disk. Consequence, stated plainly: a restart loses the
  cache and costs one refresh of 6 credits. That is acceptable and bounded.
- **No background polling.** Fetch happens on demand, once per window. A
  scheduled job is not required for a once-daily product and would spend credits
  for nothing.

## 6. Timeouts, retries, backoff

- Connect timeout ~5s, read timeout ~10s. A hung provider must not hang a page.
- **429** (`EXCEEDED_FREQ_LIMIT`): honour `Retry-After` when present, otherwise
  back off ~2s, then 4s. Maximum 2 retries. The provider documents that 429s can
  occur even below the limit due to how requests arrive.
- **5xx / network**: same bounded backoff, then give up for this run.
- **401/403/404-type errors**: no retry. A bad key or bad sport key does not fix
  itself, and retrying burns time.
- **`OUT_OF_USAGE_CREDITS`**: no retry, and stop fetching for the rest of the
  month (see §8).
- Requests are spaced (~1s apart) rather than fired concurrently. Six calls per
  run against a 30-calls-per-second limit does not need concurrency, and spacing
  makes 429s less likely.

## 7. Independent failure handling

Each competition is fetched in isolation. One failure cannot take down the run:

- a competition that fails contributes no candidates;
- the remaining competitions still evaluate;
- the payload reports what actually happened per the existing reason codes;
- a total failure reports `fixtures_unavailable`, never a fabricated price.

Selection then runs over whatever candidates genuinely qualified. Because the
product is one accumulator per day, a partial fetch reduces candidate quality but
never manufactures a selection. If nothing qualifies, the answer is
**No qualified Banker today** with the true reason.

## 8. Quota budget and exhaustion

Verified cost model: **1 credit per market per region per request**. `/v4/sports`
is free. Historical odds are unavailable on the free plan, so no backfill is
possible or attempted.

| Schedule | Requests/day | Credits/day | Credits/month (30d) | % of 500 |
|---|---|---|---|---|
| Once daily (proposed) | 6 | 6 | **180** | 36% |
| Twice daily | 12 | 12 | 360 | 72% |
| Three times daily | 18 | 18 | 540 | **exceeds** |

**Maximum expected consumption under the proposed schedule: 180 credits/month,
36% of the free allowance**, leaving 320 credits of headroom.

Retry behaviour must be budgeted, not assumed away. With up to 2 retries per
competition, a bad day costs 18 credits rather than 6 (three attempts across six
competitions). If *every* day degraded that way the month would cost 540 and
**breach the 500 allowance**, so retries cannot be left unbounded:

| Scenario | Credits/month | Fits 500? |
|---|---|---|
| Nominal, once daily | 180 | Yes, 36% |
| Nominal, twice daily | 360 | Yes, 72% |
| Every day fully retried (18/day) | 540 | **No** |

Therefore a hard guard is mandatory, not optional:

- read `x-requests-remaining` from every response and keep a running month total;
- cap daily spend at 12 credits (6 nominal plus 6 retry headroom), which bounds the
  month at 360 even in a degraded period;
- stop opening new fetches when remaining drops below a reserve floor of 40;
- the reserve exists so a late-month failure cannot starve the daily product.

Exhaustion policy, stated as behaviour rather than intention:
- track `x-requests-remaining` from every response;
- on `OUT_OF_USAGE_CREDITS`, stop fetching immediately for the rest of the month;
- below the reserve floor, stop fetching new data and stop publishing;
- serve the honest reason rather than a stale price presented as current;
- never publish an accumulator whose quotes were not freshly verified;
- never retry an exhaustion error: it cannot succeed and wastes the month's
  remaining allowance.

The 10-requests-per-minute figure used in earlier drafts was an assumption and is
**withdrawn**. The documented limit is 30 calls per second, and the binding
constraint is the monthly credit allowance, not the per-second rate.

## 9. Attribution

Optional per the provider, so it is cheap goodwill: "Odds data by The Odds API"
in the Banker view, linked, next to the disclaimer. It must not imply endorsement
of MatchLab's predictions.

## 10. Provenance and the restart problem

Attestation is what makes a quote publishable. Phase C1's registry is process
memory, so after a restart nothing can re-establish provenance and all history is
withheld (fail closed, by policy). Phase C2 must fix this properly:

- attestation must be **durable**: signed record, or a persisted attestation
  store, or re-verification of every leg at publication time;
- it must survive restart and multiple workers;
- it must not become a new bypass: a stored signature must not be treated as
  proof that a price was genuine if the signing key is available to callers.

Until that exists, the honest behaviour is: publication works within a process,
history is withheld after restart, and the UI reports the withholding.

## 11. Tests required before any live price is displayed

1. Adapter returns `Quote` objects that pass structural validation.
2. A non-numeric, missing, or `<= 1.00` price is rejected.
3. 429 triggers bounded backoff and then gives up; no infinite retry.
4. `OUT_OF_USAGE_CREDITS` stops fetching and publishes nothing.
5. Single-flight: N concurrent callers produce one upstream request.
6. One competition failing leaves the others evaluated.
7. No raw provider odds or credential appears in any public response.
8. Publication still refuses unverified quotes, and the combined price is still
   recomputed from the attested legs.
9. Restart withholds pre-restart history rather than trusting it.

## 12. Activation checklist (each step needs explicit CEO approval)

1. Create the account and obtain a key. **Not authorised.**
2. Place the key in the Render environment. **Not authorised.**
3. Implement the adapter against this design.
4. Run the full suite plus the new provider tests.
5. Deploy to a preview, never production. **Not authorised.**
6. Observe one full daily cycle against real quotas.
7. Only then consider production.

## 13. Remaining risks

- **Free plan has no historical odds**, so the 2.00-5.00 band cannot be
  validated retroactively. The 53 three-leg accumulators in the backtest still
  have zero real prices, and that gap cannot be closed on the free plan.
- **Quota is monthly and resets**, so a burst of manual testing early in a month
  can starve the daily product later in it.
- **Provider coverage per competition is unverified.** A competition may have no
  bookmaker coverage at all, which would report `no_verified_odds` permanently
  for that competition.
- **Attribution and terms can change.** The approval is dated; the terms page was
  last updated 31 August 2026. Re-read before launch.
- **Durability of attestation** (§10) is unsolved and blocks trustworthy history.
