# Banker Of The Day - public API contract and the price-display blocker

**Status: public API disclosure of individual bookmaker prices has not been
explicitly confirmed by the provider. Written clarification is required before
implementation. This is an open question, not a provider prohibition, and it is
not a settled design.**

**Current code state:** the public contract described in §2 is implemented and
merged in `main` at `d9a0d42`. Individual prices, bookmaker names, quote
timestamps and combined odds are **not** published, and no flag or environment
variable can publish them (§5).

Related: `docs/banker-provider-approval.md` (what the provider actually approved),
`docs/banker-phase-c2-integration.md` (the integration design),
`docs/audit-2026-11-25/PROJECT-HISTORY.md` (how the contract reached this state).

## 1. Three permissions, not one

The provider approved, in writing:

- **commercial display of odds on the MatchLab website**;
- **public API distribution of MatchLab's own derived probabilities and
  calculations**, subject to the API not becoming an alternative source of their
  odds data;
- **publication of daily accumulators** selected from odds.

It did not explicitly settle whether an individual bookmaker price may be exposed
as a structured field through our public JSON API.

> Public API disclosure of individual bookmaker prices has not been explicitly
> confirmed by the provider. Written clarification is required before
> implementation.

That is an unconfirmed boundary, **not** a provider prohibition. An earlier draft
of our documentation treated the selected price as "permitted publication
metadata"; that was our reading, not their statement, and it has been withdrawn.
The three permissions - website display, derived API data, raw-price API
disclosure - must not be treated as interchangeable.

## 2. Current public contract

This section describes what `GET /api/banker` actually returns today. It was
verified against the merged module rather than copied from an earlier design.

Public responses are built from **allowlists**, not by removing known-bad fields.
Anything not named in an allowlist cannot leave the process, and a restricted set
is applied last so it wins over any allowlist.

### 2.1 Top level

`date, state, reason, detail, today, history, performance, quarantined_records,
legs, candidates, evaluated, eligible, threshold, max_legs, independence_estimate,
competitions_checked, competitions_failed`

`combined_odds` is **not** in this list. It is absent, not null.

`competitions_checked` and `competitions_failed` say how much of the calendar
could actually be read. A competition that fails upstream is counted and
skipped, so a rate-limited league cannot be mistaken for an empty one.

`candidates` carries up to three of the day's strongest predictions, ranked by
model probability, whenever no accumulator qualifies. Each entry uses the same
per-leg allowlist as §2.2: fixture, selection and model probability only. It
exists so a blank card can explain itself, and it never carries a price.

### 2.2 Each leg

| Field | Kind | Note |
|---|---|---|
| `fixture_id` | fixture data | football-data.org |
| `home_team`, `away_team`, `competition`, `kickoff_utc` | fixture data | already public on the site |
| `selection` | **derived** | MatchLab's pick |
| `model_probability` | **derived** | Elo model output |

Seven fields. `quoted_odds`, `bookmaker` and `quoted_at` are **not** in this list
and do not appear in any public response.

### 2.3 Performance block

`total_published, won, lost, void, pending, settled, win_rate,
longest_win_streak, longest_loss_streak`

`odds_min` and `odds_max` are **not** published. They are combined accumulator
prices in aggregate: publishing a range over prices that are themselves withheld
would defeat the withholding.

### 2.4 Restricted fields

A fixed set is refused at every depth, even if an allowlist is later widened:

`quoted_odds, quoted_at, bookmaker, bookmakers, price, prices, decimal_odds,
odds, combined_odds, odds_min, odds_max, provider, provider_response,
provider_verified, raw, signature, signatures, key_id, attestation,
attestations, source, verification_method, verified_at`

### 2.5 Settlement events

Stored settlement history is caller-supplied data, so it is rebuilt rather than
filtered. Each event may carry only `at` (a string) and `leg_statuses` (a mapping
of known fixture ids to a permitted status). Unknown fields, unknown fixture ids,
invalid statuses, non-dict events and nested values are dropped, so no depth of
nesting can carry a price through.

### 2.6 What the client does with a withheld price

`web/app.js` retains a branch that would render a per-leg price if the payload
carried one, and it always shows "price unavailable" today because the server
sends neither `quoted_odds` nor `bookmaker`. The server, not the client, is the
control: a price cannot reach the client to be rendered. For the combined total
the card reads "combined price withheld pending provider clarification and
separate CEO approval".

Enforced by `tests/test_banker_public_allowlist.py` (43 tests) and
`tests/test_banker_leakage.py` (5 tests).

## 3. Why this cannot be split by wording alone

The public site is a no-login JavaScript client. `web/app.js` fetches
`/api/banker` and renders the card directly from that JSON:

```js
const price = leg.quoted_odds != null && leg.quoted_odds > 0
  ? `<span class="banker-price">${Number(leg.quoted_odds).toFixed(2)}</span>`
  : `<span class="banker-price-missing">price unavailable</span>`;
```

There is no server-side rendering of the card. The JSON endpoint *is* the
website's data transport, and the site is public with no login. Therefore, today,
"display the price on our website" and "serve the price from our public API" are
the same act performed once. A distinction that exists only in prose would not
change what a third party can actually retrieve.

That is why the withholding had to be implemented in the serializer, not merely
stated in documentation.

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
"Banker" without a price is not the product the CEO specified, and the 2.73-5.86
band becomes unverifiable to the reader.

**Option C - keep the price, obtain written confirmation.** Ask the provider
whether a single selected bookmaker price per published leg, served from our
public JSON alongside derived data, is acceptable.
*Trade-off:* keeps the product intact, but depends on an answer we do not have.

**Recommendation: C, prepared behind B.** Do not ship a public price feed on an
assumption. Prepare the derived-only contract so B can be switched on if the
answer is no, and ask the question now so C can proceed if it is yes.

## 5. What is implemented, and what is still only a proposal

An earlier version of this section described a "derived-only contract" as "a
specification, not an implementation … nothing in this section is wired up". That
is no longer true, and in one respect it was never true of the code that shipped.

**Implemented and merged** (PR #8, merge `d9a0d42`):

- the fail-closed allowlists in §2;
- `combined_odds`, `odds_min` and `odds_max` withheld permanently;
- per-leg `quoted_odds`, `bookmaker` and `quoted_at` withheld;
- settlement events projected through their own schema;
- fixed-string odds-failure `detail`, so exception text cannot carry a value.

**Not implemented, still a proposal:**

- a per-leg `price_status` of `verified` or `unavailable`, so a reader is told a
  verified price exists without being served it;
- a top-level `odds_disclosure` of `withheld_pending_provider_clarification`.

Both remain unimplemented. They are not required for the withholding to be safe;
they are a transparency improvement. Adding them is a separate change needing its
own review.

### No flag can publish a price

There is **no** switch, feature flag, environment variable or approval mechanism
that enables publication of `combined_odds`, `odds_min` or `odds_max`.

A `BANKER_PUBLISH_COMBINED_ODDS` variable existed briefly during PR #8 and was
deleted (`477567c`). A default-off environment variable is still a switch, and a
misconfigured deployment would have published a price with neither provider
clarification nor CEO approval. It is gone: the flag, its truthy set and its
reader no longer exist in the module, and the three fields are named in the
restricted set so no later allowlist edit can reintroduce them.

Setting that variable today, to any value, changes nothing. Tests assert this
explicitly across ten values plus four end-to-end cases, and a test asserts the
mechanism itself is absent.

Publishing a combined accumulator price requires **both** written provider
clarification **and** separate CEO approval. Neither exists.

## 6. Prohibitions that hold regardless of the answer

- no provider response payload and no `bookmakers` array in any public response;
- no prices from bookmakers we did not select;
- no multi-market or multi-region dumps;
- no endpoint accepting arbitrary fixture/competition/market parameters to return
  odds. That would be the "alternative odds source" the approval forbids.

Enforced today by `tests/test_banker_leakage.py` and, more strictly, by the
allowlists tested in `tests/test_banker_public_allowlist.py`.

None of the above is a statement that the provider has forbidden disclosure of an
individual selected price. That specific question is open, and is recorded above
as awaiting written clarification.

## 7. Open question, and why implementation waits

> Public API disclosure of individual bookmaker prices has not been explicitly
> confirmed by the provider. Written clarification is required before
> implementation.

We are holding implementation on our own caution, **not** because the provider
prohibited it. It is also not a documentation defect, and it cannot be resolved
by rewording: the public client renders the price from the same JSON a third
party can call.

Until resolved: the provider stays disconnected, so no price exists to leak, and
the public payload omits every price field entirely. The blocker therefore has no
production effect today, and none after a deployment either, because the
withholding is in the serializer rather than in the absence of data. It becomes
relevant only when a real price enters the system, which is why it must be
settled before Phase C2.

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
