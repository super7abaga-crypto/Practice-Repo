# MatchLab - executive report

**To:** CEO · **Date:** 25 November 2026 · **Scope:** post-merge audit of `d9a0d42`
**Status:** read-only audit complete; corrections proposed in this PR

## Where the project stands

`main` is `d9a0d42`, clean, with 232 tests passing locally and in CI on that exact
commit. Seven PRs are merged (#1, #2, #3, #4, #6, #7, #8); only PR #5 remains
open. Production still runs `319938d`, the Champions League commit from 24
November, so nothing built since has been served to a user.

The Banker Of The Day foundation is therefore implemented, reviewed and green,
but undeployed: the selection, API and privacy logic are merged and tested, while
the live odds product is not operational. There is no provider, no price, no
scheduler and no durable storage, and none of it is served in production.

## What the hardening work delivered

Four of the seven merges were product work: a frontend redesign, authentication,
public access, and Champions League ratings. The last three were hardening, and
that is where the durable value sits.

The Banker work began with a model that could be talked into trusting itself.
Eleven defects in the code were found and fixed on the branch between `00f473c`
and `1f5ffe8`, five of them security-relevant. A further documentation defect,
left stale by the merges, is fixed in this PR. Separately, the history document
records process and data failures that are not defects in our code.

1. A caller-supplied flag could mark a quote as provider-verified.
2. Test hooks lived inside the production module.
3. The public API serialised per-leg prices, bookmaker names and a combined price.
4. The projection was shallow, so settlement events carried anything through.
5. A default-off environment flag could publish a combined price without authority.

Each is fixed, and each fix is pinned by a test that fails if the defect returns:
7 tests guard the allowlist, 11 the settlement schema, 18 the withholding. Those
negative proofs matter more than the pass count, because they are what stops the
next change quietly reopening the hole.

## The defect this audit found, and this PR fixes

Two documents described a contract that no longer exists. The contract document
listed `combined_odds`, `quoted_odds`, `bookmaker` and `quoted_at` as part of the
live public contract, and then called its withheld variant "a specification, not
an implementation … nothing in this section is wired up" when the withholding is
precisely what ships. The status document stopped at PR #6 and still reported 189
tests.

No code was affected. But anyone building against that document would have been
misled about what the API returns, and it sat in the repository as if authoritative.

Both are corrected here, and the audit record is preserved alongside them. This PR
changes documentation only: no Python, JavaScript, CSS, test or data file.

## Recommended next three actions

**1. Merge this documentation correction.** It is the cheapest item on the list and
it removes the only inaccuracy found. No application runtime or deployment
impact: this is a documentation-only correction, subject to normal factual review.

**2. Decide the deployment of `d9a0d42`.** The merged foundation is safe to expose:
with no provider connected, `/api/banker` would return `state: unavailable`, no
prices and no combined odds, because the withholding is in the serializer rather
than in the absence of data. Deploying makes production match `main` and lets the
card be exercised against real hosting before any odds exist. Deferring is
defensible, but the gap is now five merges wide and widening.

**3. Decide PR #5.** It has been frozen at `2e8fba7` since 24 November while `main`
moved three times. The ratings rebuild is the only work in flight that improves
prediction quality, and its review is the oldest outstanding item. It should be
reviewed, then merged or formally abandoned; leaving it frozen carries a rising
rebase cost.

## What I would not do next

Do not start Phase C2. Provider integration, durable attestation and scheduling all
depend on decisions that are still open (provider account, expenditure, job
creation) and on a licensing boundary that is unresolved. Building them now would
produce code that cannot be run.

Do not publish combined odds. The requirement is written provider clarification
**and** separate approval. Neither exists, and the code now has no switch that
could publish them even by accident.

## Boundaries observed

No application code, test or data modified. No merge, deploy, account, credential,
database, scheduled job, spend, provider connection or email. PR #5 untouched. No
bookmaker price or combined odds published. Phase C2 not begun.

## Evidence

- `PROJECT-HISTORY.md` - every defect, correction and decision, with commits.
- `IMPLEMENTATION-REGISTER.md` - every delivered unit and its proof.
- `RISK-AND-DECISIONS-REGISTER.md` - 13 risks, prioritised work, and the ten
  decisions that are yours.
- `../banker-status.md` - current state, merge record, merged versus deployed.
- `../banker-public-api-contract.md` - the contract as actually implemented.
