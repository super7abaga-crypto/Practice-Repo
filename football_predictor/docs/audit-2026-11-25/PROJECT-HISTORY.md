# MatchLab - project history: defects, corrections and decisions

**Audit date:** 25 November 2026
**Audited commit:** `d9a0d42fe953ea6e0f7f673e8bddb1c9c71db4de`
**Audit type:** read-only. No application code, test, data or documentation file
was modified during the audit. No merge, deploy, account, credential, database,
job, spend or provider connection was performed.

This document is the **narrative**: how each defect was found, what was wrong,
and what corrected it. Current state - merge chain, test counts, what is deployed,
and the standing restrictions - is recorded in `docs/banker-status.md`. The
per-change evidence is in `IMPLEMENTATION-REGISTER.md`.

## 1. Verified state at audit time

`main` was `d9a0d42`, the working tree clean, 48 tracked files under
`football_predictor/` out of 101 in the repository, and 232 tests passing
locally and in CI run `45706132285`. PR #5 was open and unmerged at
`2e8fba7`, confirmed not an ancestor of `main`. Production ran `319938d`.
Full detail in `docs/banker-status.md`.

## 2. Defects, weaknesses and incorrect assumptions

Each entry records what was wrong, how it surfaced, and the correction applied.

### 2.1 Prediction leakage in a ratings impact simulation
An earlier simulation replayed ratings through 23 November 2026 and then scored
the 620 already-finished 2026/27 fixtures with them. That measured display change,
not accuracy.
**Correction:** clean walk-forward replay (predict, then update). The figures
produced by that method - log loss 0.9589, Brier 0.5642, accuracy 0.547 - belong
to the evaluation on PR #5's branch, which remains **frozen and unmerged**; they
are not a property of `main`.

### 2.2 The independence product presented as a validated win probability
Multiplying per-leg probabilities was being shown as though it were a validated
accumulator probability.
**Correction** (`16f4607`): removed from the published card; retained internally
only as "unvalidated independence-based estimate". 49.06% (26/53) remains a
separate historical measurement, never a promise.

### 2.3 A caller-supplied flag could make a quote "verified"
A caller could pass `provider_verified=true` with
`verification_method="provider_response"` and the quote reached the qualified
path. A bookmaker label proved nothing.
**Correction** (`cd8a857`): `banker_verification.py` attestation registry keyed by
SHA-256 of (fixture, selection, bookmaker, canonical 2-dp price, quoted_at);
forgeable fields removed from `Quote` so `provider_verified=True` raises
`TypeError`.

### 2.4 Test-registration hooks lived inside the production module
`register_for_tests()`, `clear_for_tests()` and a `BANKER_TEST_VERIFICATION` env
flag sat in the shipped module.
**Correction** (`387014f`): hook and env reads deleted; injectable
`AttestationRegistry` with an empty `PRODUCTION_REGISTRY`; seeding moved to
`tests/conftest.py` and `tests/support.py`.

### 2.5 History provenance bypass and an unverified combined price
Stored records could be served without revalidating provenance, and a supplied
`combined_odds` could vouch for itself.
**Correction** (`c2d2c7b`): records revalidated before serving, combined price
recomputed from attested leg prices, orphan comment removed.

### 2.6 Documentation claimed there was no CI, while CI existed
`banker-status.md` asserted no CI was configured.
**Correction** (`dd9a342`), then the bullet was moved out of "Failures" into its
own section (`e6d3ea6`).

### 2.7 PR #6 description contradicted the provider position
It claimed both provider requests were pending and Q2-Q4 unanswered, after
written approval had arrived.
**Correction** (`638a399`, `709140a`): recorded what The Odds API approved, kept
football-data.org separate and unanswered, and stated the raw-price boundary as
unconfirmed rather than prohibited.

### 2.8 The public API serialised price data
`/api/banker` emitted `quoted_odds`, `bookmaker` and `quoted_at` per leg, plus
`combined_odds`, plus `performance.odds_min` and `odds_max`. These were null only
because no quote exists, so the leak would have appeared on the first live fetch.
Odds-failure `detail` strings also interpolated the offending value into the
public response.
**Correction** (`b60db86`): strict fail-closed allowlists
(`PUBLIC_LEG_FIELDS`, `PUBLIC_RECORD_FIELDS`, `PUBLIC_PERFORMANCE_FIELDS`,
`PUBLIC_PAYLOAD_FIELDS`), `RESTRICTED_FIELDS` applied last and winning over any
allowlist, final projection in `build_payload`, fixed-string `detail`, and
`app.js` no longer rendering a withheld price as `0.00`.

### 2.9 The projection was shallow: settlement events leaked
`settlement_events` were published verbatim from storage, and `append_settlement()`
stored the caller's whole dictionary after validating only `leg_statuses`. Any
extra field, at any depth, could carry a price or a provider blob into the
response.
**Correction** (`d8b4948`): `SETTLEMENT_EVENT_FIELDS = ("at", "leg_statuses")`
enforced at the write boundary; events rebuilt from validated scalars at the read
boundary; unknown fixture ids, invalid statuses, non-dict events and nested values
dropped; `latest_statuses()` skips malformed events so corrupt history cannot
raise into the request path. Legitimate won/lost/void settlement verified
unchanged.

### 2.10 A default-off environment flag was treated as an approval mechanism
`BANKER_PUBLISH_COMBINED_ODDS` could publish `combined_odds`, `odds_min` and
`odds_max`. A default-off variable is still a switch, and a misconfigured
deployment would have published a price with no provider clarification and no CEO
approval.
**Correction** (`477567c`): the flag, its truthy set and its reader were deleted;
the three fields left every allowlist and joined `RESTRICTED_FIELDS`;
`serialise_record` no longer constructs the field; `evaluate_today` computes the
combined price only for the band verdict. Reintroducing publication fails 18
tests.

### 2.11 Stale wording implied the flag still existed
The `serialise_record` docstring and the `app.js` withheld message still described
flag-gated publication.
**Correction** (`1f5ffe8`): docstring states the price is never included; the UI
reads "combined price withheld pending provider clarification and separate CEO
approval". Documentation-only, 232 tests still passing.

### 2.12 Process and data failures
- GitHub returned HTTP 500 once when opening PR #6; no PR was created before
  retrying.
- football-data.org returns an odds **stub** on all 7,614 cached fixtures - zero
  real prices.
- The free plan cannot fetch historical odds, so the 2.00-5.00 band cannot be
  validated retroactively; the 53 backtest accumulators still have no real prices.
- The "10 requests per minute" figure belonged to football-data.org and stays
  unverified; The Odds API's documented limits are 500 credits/month and 30
  calls/second.
- An end-to-end test was once silently skipped through pytest-django fixture
  binding; it is now bound correctly and runs.

### 2.13 Documentation left stale by the merges
Found by this audit and corrected in the accompanying documentation PR.
`docs/banker-status.md` stopped at PR #6, reporting `54a8ec4`, base `319938d`,
27 files and 189 tests - all superseded. `docs/banker-public-api-contract.md` §2
still listed `combined_odds` at top level and `quoted_odds`, `bookmaker`,
`quoted_at` and `combined_odds` per leg as the *current* contract, none of which
has been in it since `b60db86`, and §5 described the withheld variant as "a
specification, not an implementation … nothing in this section is wired up" when
the withholding is precisely what ships.

## 3. Test evidence

| Evidence | Result | Source |
|---|---|---|
| Full suite on `d9a0d42` | 232 passed | local `pytest tests/ -q` |
| CI push on `d9a0d42` | run `45706132285` success, 232 passed | GitHub Actions |
| CI pull_request on `1f5ffe8` | run `45705725782` success, 232 passed | GitHub Actions |
| CI on PR #6 head `e6d3ea6` | runs `45699506784`, `45699498039` success, 189 passed | GitHub Actions |
| CI on PR #7 head `572c851` | run `45700210705` success, 189 passed | GitHub Actions |
| Engine identity | `elo.py`, `storage.py`, `live_data.py`, `main.py`, `data/ratings_snapshot.json` unchanged `319938d` → `d9a0d42` | `git diff --quiet` |
| Negative proof, allowlist | reverting the serializer fails 7 tests | PR #8 record |
| Negative proof, settlement | reverting both guards fails 11 tests, including the route test | PR #8 record |
| Negative proof, withholding | reintroducing publication fails 18 tests | PR #8 record |

All nine CI run IDs above were re-verified against the GitHub API during this
audit; each is a real run, green, on the head stated.

## 4. Decisions and restrictions approved by the CEO

1. **Engine protection.** `elo.py`, `storage.py`, `live_data.py`, `main.py`, the
   Elo engine, prediction calculations and `data/ratings_snapshot.json` are not to
   be modified without explicit approval.
2. **Public site.** No login; direct public access preserved.
3. **Secrets.** Provider keys live only in server-side Render environment
   variables, never in the repo, the frontend or API responses.
4. **Authorisation gates.** Merges, deployments, provider accounts, API
   credentials, subscriptions, paid upgrades, provider emails and any spend each
   require explicit authorisation.
5. **PR #5 freeze.** Remains open at `2e8fba7`; production stays on `319938d` until
   separate approval.
6. **Banker product rules.** 1X2 only; minimum two and maximum three legs (still
   *proposed*); each leg at least 70% model probability; combined quoted odds
   2.00-5.00 inclusive from multiplied quoted prices; deterministic; never forced;
   no 80-85% or guaranteed/fixed claims; six distinct reason codes.
7. **Gate 1 scope.** Public API privacy hardening only, in a separate PR:
   fail-closed allowlist, no bookmaker prices, names, raw payloads, signing keys or
   internal signatures, combined odds withheld, synthetic non-null quote tests.
8. **Documentation-only corrections** must not modify Python, JavaScript, CSS,
   tests, API behaviour or data, must show exact before/after wording, and must
   not claim a test run that was not performed.
9. **CI claims** must rest on checks GitHub actually executed on the current head.
10. **Provider position.** The Odds API approval covers commercial display,
    derived calculations through the public API subject to the
    no-alternative-odds-source restriction, and daily accumulator publication.
    Raw-price disclosure remains an unconfirmed boundary. Combined accumulator
    odds are withheld pending written clarification **and** separate CEO approval.
    football-data.org is separate and unanswered.

## 5. Provider permissions and licensing

| Question | Provider | State |
|---|---|---|
| Commercial display of odds on the website | The Odds API | **Approved in writing**, 25 Nov 2026 |
| Derived probabilities/calculations via the public API | The Odds API | **Approved**, subject to the API not becoming an alternative odds source |
| Publishing daily accumulators built from odds | The Odds API | **Approved** |
| Attribution | The Odds API | Optional |
| Historical odds retention | The Odds API | No restriction, but the free plan cannot *fetch* history |
| **Individual raw bookmaker-price disclosure via the public API** | The Odds API | **Unconfirmed boundary.** Written clarification required. Not a prohibition. |
| **Combined accumulator odds publication** | The Odds API | **Withheld.** Needs written clarification *and* separate CEO approval |
| Fixtures, attribution, caching, commercial use | football-data.org | **Unanswered.** Silence is not permission. Attribution stays prospective. |

## 6. Incomplete or requiring further work

1. **No live odds.** `quotes_by_fixture` is empty; every publication is blocked.
2. **No provider integration.** `banker_provider.py` does not exist.
3. **Attestation is process memory.** Trust does not survive a restart, so
   pre-restart history is withheld.
4. **No durable storage or scheduler.**
5. **Raw-price and combined-odds permissions unresolved.**
6. **football-data.org permission unanswered.**
7. **PR #5 unmerged.**
8. **Nothing deployed since `319938d`.**
9. **Free-tier cold start.** First request after idle returns 502 or takes ~1
   minute.
10. **Free-tier Postgres expires** 30 days after creation, if one is created.

## 7. Evidence index

- `docs/banker-status.md` - current state, merge record, deployed versus merged.
- `docs/banker-public-api-contract.md` - the contract as implemented.
- `docs/banker-provenance.md` - what the trust boundary proves and does not.
- `docs/banker-provider-approval.md` - the written approval and its limits.
- `docs/banker-phase-c2-integration.md` - integration design and quota budget.
- `docs/banker-cross-competition.md` - six-competition aggregation design.
- `IMPLEMENTATION-REGISTER.md` - every change and its proof.
- `RISK-AND-DECISIONS-REGISTER.md` - risks and open decisions.
- `EXECUTIVE-REPORT.md` - summary and recommendation.
