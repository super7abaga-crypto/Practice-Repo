# Banker Of The Day - public API contract and the price-display blocker

**Status: the public API currently returns a raw quoted bookmaker price, and that
is not yet authorised. This is an open blocker, not a settled design.**

Related: `docs/banker-provider-approval.md` (what the provider actually approved),
`docs/banker-phase-c2-integration.md` (the integration design).

## 1. The two permissions are not the same permission

The provider approved, in writing:

- **commercial display of odds on the MatchLab website**;
- **public API distribution of MatchLab's own derived probabilities and
  calculations**, subject to the API not becoming an alternative source of their
  odds data;
- **publication of daily accumulators** selected from odds.

It did not say that a bookmaker's quoted price may be served as structured data
from our public JSON API. An earlier draft of our documentation treated that as
"permitted publication metadata". That was our reading, not their statement, and
it has been withdrawn.

## 2. Current public contract

`GET /api/banker` returns (top level):

`date, state, reason, detail, today, history, performance, quarantined_records,
legs, evaluated, eligible, threshold, max_legs, combined_odds,
independence_estimate`

Each entry in `legs` (and each published leg inside `today`/`history`) carries:

| Field | Kind | Note |
|---|---|---|
| `home_team`, `away_team`, `competition`, `kickoff_utc` | fixture data | football-data.org, already public on the site |
| `selection`, `market` | **derived** | MatchLab's pick |
| `model_probability` | **derived** | Elo model output |
| `quoted_odds` | **raw provider price** | the item in question |
| `bookmaker` | **raw provider attribution** | the item in question |
| `quoted_at` | **raw provider timestamp** | the item in question |
| `combined_odds` | **raw, derived by multiplication** | product of the above |

So the contract currently exposes four price-bearing fields.

## 3. Why this cannot be split by wording alone

The public site is a no-login JavaScript client. `web/app.js` fetches
`/api/banker` and renders the card directly from that JSON:

```js
const price = leg.quoted_odds != null && leg.quoted_odds > 0
  ? `<span class="banker-price">${Number(leg.quoted_odds).toFixed(2)}</span>`
  : ...
...
<span class="banker-total-value">${Number(record.combined_odds).toFixed(2)}</span>
```

There is no server-side rendering of the card. The JSON endpoint *is* the
website's data transport, and the site is public with no login. Therefore, today,
"display the price on our website" and "serve the price from our public API" are
the same act performed once. A distinction that exists only in prose would not
change what a third party can actually retrieve.

## 4. Options

**Option A - server-rendered price, derived-only JSON.** `serve.py` renders the
Banker card to HTML server-side; `/api/banker` drops `quoted_odds`, `bookmaker`,
`quoted_at` and `combined_odds`. The price appears on the page as prose/markup,
not as a queryable field.
*Trade-off:* separates the two uses in substance, but the HTML is still public
and still scrapeable, so it does not fully escape the "alternative source"
concern. It also changes the frontend rendering model and the JSON contract.

**Option B - withhold the price entirely until clarified.** `/api/banker` returns
selections and probabilities only; the card shows the pick, the model probability
and the combined price band status without a numeric price.
*Trade-off:* unambiguously compliant, but materially weakens the product: a
"Banker" without a price is not the product the CEO specified, and the 2.00-5.00
band becomes unverifiable to the reader.

**Option C - keep the price, obtain written confirmation.** Ask the provider
whether a single selected bookmaker price per published leg, served from our
public JSON alongside derived data, is acceptable.
*Trade-off:* keeps the product intact, but depends on an answer we do not have.

**Recommendation: C, prepared behind B.** Do not ship a public price feed on an
assumption. Prepare the derived-only contract so B can be switched on if the
answer is no, and ask the question now so C can proceed if it is yes.

## 5. Derived-only contract (ready to switch on)

If the price must be withheld, `GET /api/banker` returns:

- top level unchanged except `combined_odds` removed;
- per leg: fixture data, `selection`, `market`, `model_probability`;
- a per-leg `price_status` of `verified` (withheld from the payload) or
  `unavailable`, so the reader is told a verified price exists without being
  served it;
- a top-level `odds_disclosure` of `withheld_pending_provider_clarification`.

That last field is what keeps the site honest: it states *why* no price is shown,
rather than implying none exists. It must never be used to imply a price the
system does not have.

This is a specification, not an implementation. Nothing in this section is wired
up, and the live contract is unchanged.

## 6. Prohibitions that hold regardless of the answer

- no provider response payload and no `bookmakers` array in any public response;
- no prices from bookmakers we did not select;
- no multi-market or multi-region dumps;
- no endpoint accepting arbitrary fixture/competition/market parameters to return
  odds. That would be the "alternative odds source" the approval forbids.

Enforced today by `tests/test_banker_leakage.py`.

## 7. Blocker

**Publishing a raw quoted price through `/api/banker` is blocked pending explicit
provider clarification.** It is not a documentation defect and it cannot be
resolved by rewording: the public client renders the price from the same JSON a
third party can call.

Until resolved: the provider stays disconnected, so no price exists to leak, and
the live payload carries `quoted_odds: null` with `price unavailable`. The
blocker therefore has no production effect today. It becomes live the moment a
real price enters the system, which is why it must be settled before Phase C2.

## 8. Drafted clarification question (NOT SENT)

Requires explicit CEO approval before it is sent through an authorised channel.
No authorised email route currently exists.

> Subject: Clarification - single selected price in a public JSON response
>
> Thank you for your written response of 25 November 2026 confirming commercial
> display of odds on our website, distribution of our own derived probabilities
> and calculations through our public API, and publication of daily accumulators.
>
> One point remains unclear to us, and we would rather ask than assume.
>
> Our website is a public, no-login JavaScript application that renders from a
> JSON endpoint. As a result, a bookmaker price displayed on our page is
> simultaneously retrievable as a structured field from that endpoint.
>
> Our intended use is narrow: for each daily accumulator of at most three legs, we
> would serve **one** price - the single bookmaker quote actually used for each
> selected leg, with its timestamp - alongside our own derived probabilities. We
> would not serve other bookmakers' prices, other markets, historical price
> series, or any endpoint that accepts parameters to look up odds on demand.
>
> Specifically: is serving that single selected price per leg, in a public JSON
> response that also contains our derived data, acceptable under our existing
> agreement? Or would you require that the price be displayed only within the
> rendered page and not exposed as a retrievable field?
>
> If neither matches your expectation, we would welcome a description of the
> boundary you would prefer, and we will design to it.
