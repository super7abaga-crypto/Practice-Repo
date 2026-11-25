# Banker Of The Day - provider licensing approval

**Provider:** The Odds API (`the-odds-api.com`)
**Response received:** 25 November 2026
**Applies to:** The Odds API only. See "Scope" below.

This file records a concise summary of a written response received by the CEO.
The original email is retained as supporting evidence outside this repository and
is deliberately not reproduced here in full.

## What was confirmed

| # | Confirmed | Boundary that comes with it |
|---|---|---|
| 1 | The free plan carries the same licensing rights as paid plans, including commercial display of odds on our website. | Rights are equal; quotas are not. The free plan's 500 monthly credits still bind. |
| 2 | MatchLab may distribute its **own derived** probabilities and calculations through its public API. | Explicitly conditional: that API must **not** become an alternative source of The Odds API's odds data. |
| 3 | No restrictions on historical data retention. | Retention of lawfully obtained data is unrestricted. It does not grant historical *access*: historical odds are unavailable on the free plan (`HISTORICAL_UNAVAILABLE_ON_FREE_USAGE_PLAN`). |
| 4 | Using odds to select and publish daily accumulators is permitted. | The published product must still meet the Banker selection rules unchanged. |
| 5 | Attribution is optional but appreciated. | Optional, not forbidden. We will attribute anyway (see the C2 design). |
| 6 | No specific caching or display requirements. | Standard account quotas and rate limits still apply. |

## Derived MatchLab data versus raw provider odds

This distinction is the heart of point 2 and governs every public response.

**Approved for public exposure (derived, ours):**
- Elo model probabilities per selection;
- the selected market and selection per leg;
- MatchLab's own reasoning and explanation text;
- settlement state and the auditable performance summary.

**Approved for display on the website:** odds themselves, including commercial
display, at parity with paid plans.

**Awaiting written clarification:** public API disclosure of individual
bookmaker prices.

> Public API disclosure of individual bookmaker prices has not been explicitly
> confirmed by the provider. Written clarification is required before
> implementation.

**This is not a provider prohibition.** The provider approved commercial display
of odds on our website, distribution of MatchLab's own derived probabilities and
calculations through the public API subject to the no-alternative-odds-source
restriction, and publication of daily accumulators using odds. It did not
explicitly settle whether an individual bookmaker price may be exposed as a
structured field through our public JSON API. Website display, derived API data
and raw-price API disclosure are three distinct permissions; an earlier version
of this document treated the first two as covering the third. See
`docs/banker-public-api-contract.md`.

**Must not be exposed publicly (raw, theirs):**
- the provider's response payload or any `bookmakers` array;
- prices from bookmakers we did not select for the published leg;
- multi-market or multi-region price dumps;
- any endpoint that lets a caller query our service for arbitrary odds. That is
  precisely the "alternative source of the odds data" the approval excludes.

These prohibitions hold regardless of how the price-disclosure question is
resolved. They rest on the approval's explicit no-alternative-odds-source
restriction and its exclusion of raw redistribution. They are **not** a claim
that the provider has forbidden disclosure of an individual selected price: that
question is open and is recorded above as awaiting written clarification.

## The price-display question, stated honestly

An earlier version of this document asserted that the single attested price for a
published leg was permitted publication metadata and therefore safe to return
from the public API. That assertion was **our own reading, not a provider
statement**, and it is withdrawn.

What is actually established:

| Use | Status |
|---|---|
| Commercial odds display on the MatchLab website | Approved in writing |
| MatchLab-derived probabilities and calculations via public API | Approved, with the no-alternative-source restriction |
| Daily accumulator publication from odds | Approved in writing |
| Raw quoted bookmaker price via public `/api/banker` JSON | **Not established. Awaiting clarification.** |

Because the public site is a no-login JavaScript client that renders the card
from `/api/banker`, the website's price display and the public JSON currently
share one transport. That is an architectural blocker, not a wording problem, and
it is documented with options in `docs/banker-public-api-contract.md`.

## Quota and rate-limit compliance

The approval requires compliance with the actual account quotas and rate limits,
not with estimates. Verified from the provider's current documentation on
25 November 2026:

- **Free plan:** 500 credits per month (Starter, $0).
- **Cost model:** one credit per specified market, per region, per request.
- **Rate limit:** 30 API calls per second (documented under `EXCEEDED_FREQ_LIMIT`).
- **`/v4/sports`** does not count against the quota.
- **Quota telemetry:** every response carries `x-requests-remaining`,
  `x-requests-used` and `x-requests-last`.
- **Exhaustion** returns `OUT_OF_USAGE_CREDITS`.
- **Historical odds** are not available on the free plan.

These are the documented figures as published. They must be re-checked against
the account dashboard once an account is authorised, because the email confirms
only that standard quotas apply.

## Scope

This approval is from The Odds API. It is **not** transferable.

- **Football-Data.org** has **not** granted equivalent permission. Its separate
  permission request remains unanswered. No permission may be inferred from
  silence, and nothing here changes the standing of that request.
- The approval does not authorise creating an account, generating a key,
  subscribing, deploying, or connecting the provider. Those remain separate CEO
  decisions.

## Status

Evidence recorded. Provider still disconnected. No account, key, credential or
expenditure exists. No real price has entered the system.
