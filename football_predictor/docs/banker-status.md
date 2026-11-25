# Banker Of The Day - status and traceability

A single place to trace what was decided, what was corrected, what failed, and
what is still open. Newest information at the bottom of each section.

## Branch and PR

| Item | Value |
|---|---|
| Branch | `feature/banker-of-the-day` |
| PR | #6, **merged** into `main` as `54a8ec4`, **not deployed** |
| Base | `main` at `319938dade6e92777e6f1de333b0fe696da4f4b8` |
| Accepted Phase C1 head | `387014f228baf5495336be226b1253cbef9bac31` |
| History | Append-only. No rebase, squash, amend or rewrite. |

## Commit trail

| Commit | What it did |
|---|---|
| `00f473c` | Phase C1 independent foundation |
| `16f4607` | Review round 1: probability labelling, six reason codes, provenance separation |
| `cd8a857` | Quote trust boundary: attestation registry replaces caller-supplied fields |
| `387014f` | Moved test registration out of the production module (accepted C1 head) |
| `c2d2c7b` | Review round 2: history provenance bypass closed, combined price verified, orphan comment removed |
| `db3f328` | Provider approval, restart policy and Phase C2 design recorded |
| `638a399` | Provider position corrected; price disclosure marked blocked |
| `709140a` | Provider-permission wording corrected for price disclosure |
| `a43b6f9` | GitHub Actions CI added (full suite, Python 3.11, read-only) |
| `dd9a342` | Stale "no CI" claim replaced with verified CI state |
| `e6d3ea6` | CI bullet moved to an "Automated testing and CI" section |
| `54a8ec4` | Merge commit: PR #6 into `main` |

## Merge record

- **PR #6 merged into `main`** on 25 November 2026 (2026-11-25T20:57:42Z UTC).
- **Merge commit:** `54a8ec47e4fafbf9649bdf43035ab3b87073f513`. Parents are
  `319938d` (previous `main`) and `e6d3ea6` (the merged PR head).
- **CI verification:** both workflows on the merged head `e6d3ea6` completed
  successfully - runs `45699506784` (pull_request) and `45699498039` (push) -
  with 189 tests passing and one third-party Starlette/httpx deprecation
  warning. These are GitHub-executed results on the merged head, not local runs.
- **Scope merged:** 27 files, +3623 / -2. Five banker modules
  (`banker_odds.py`, `banker_records.py`, `banker_selection.py`,
  `banker_service.py`, `banker_verification.py`), an additive `serve.py`
  adapter (+68 / -0), six design and provenance documents, ten files under
  `tests/` (nine new, plus a requirements-guard addition in `test_web.py`), the
  CI workflow, and frontend additions (`app.js`, `index.html`, `styles.css`).
  `elo.py`, `storage.py`, `live_data.py`, `main.py` and
  `data/ratings_snapshot.json` are unchanged by the merge.
- **Merging does not activate live odds integration.** The provider stays
  disconnected, `quotes_by_fixture` stays empty, and no account, key or
  credential exists.
- **Merging does not authorise deployment.** Production still runs `319938d`,
  which predates the Banker work, so `/api/banker` is not served in production.

## Decisions

- **Independence product** is not a validated win probability. Computed
  internally, labelled unvalidated, never rendered on the card. Per-leg model
  probabilities stay visible.
- **Reason codes** name the real obstacle. Missing odds are never reported as a
  failed odds-band check; below 2.00 is never merged with above 5.00.
- **Authenticity** comes only from the attestation registry. A bookmaker label or
  a caller-supplied field proves nothing.
- **Persisted history** is revalidated before serving. Fail closed: withheld
  records are counted in `quarantined_records`.
- **Combined price** is recomputed from the attested leg prices before the band
  is applied. A supplied total cannot vouch for itself.
- **Restart policy:** trust does not outlive the evidence for it. Pre-restart
  history is withheld.
- **Provider:** The Odds API gave written approval on 25 Nov 2026 for this use.
  The provider remains **disconnected**; no account, key or spend exists.
- **Three permissions, not one:** website odds display, derived-data distribution
  through the public API, and raw-price disclosure through the public API are
  distinct. The first two are approved in writing. The third is open: public API
  disclosure of individual bookmaker prices has not been explicitly confirmed by
  the provider, and written clarification is required before implementation. This
  is an unconfirmed boundary, not a provider prohibition.

## Automated testing and CI

- **GitHub Actions CI is configured** in `.github/workflows/ci.yml`. The workflow
  runs the complete test suite on pull requests targeting `main` and pushes to
  `main` and `feature/banker-of-the-day`. At the reviewed commit `a43b6f9`, both
  workflow runs completed successfully, with 189 tests passing and one third-party
  Starlette/httpx deprecation warning. These results are verified on that commit;
  future commits require their own successful CI runs.

## Failures and limitations encountered

- **GitHub returned HTTP 500** once when opening PR #6. Verified no PR was
  created before retrying, to avoid a duplicate.
- **Football-data.org odds are stubs** on all 7,614 cached fixtures. Zero real
  prices in the dataset.
- **Free plan has no historical odds** (`HISTORICAL_UNAVAILABLE_ON_FREE_USAGE_PLAN`),
  so the 2.00-5.00 band cannot be validated retroactively. The 53 three-leg
  backtest accumulators still have no real prices.
- **Attestation durability is unsolved.** The registry is process memory. History
  is withheld after restart. Phase C2 must add durable attestation.
- **The 10-requests-per-minute figure** in the cross-competition design was an
  assumption about football-data.org and remains unverified. The Odds API's
  documented limits are separate (500 credits/month, 30 calls/second).

## Open items requiring CEO approval

1. Create the provider account and obtain a key.
2. Place the key in the Render environment.
3. Implement `banker_provider.py` against `docs/banker-phase-c2-integration.md`.
4. Deploy anything, anywhere.
5. Any decision on football-data.org, whose permission request is unanswered.

## Outstanding Phase C2 prerequisites

The merge does not satisfy any of these; each remains open.

1. A **trusted server-side provider integration** that fetches prices itself,
   holds the key in the deployment environment, and records bookmaker, market,
   selection, quoted decimal price and timestamp per leg.
2. A **stronger provenance mechanism** than the in-process registry: signed
   provider responses, or server-side re-verification of every leg at
   publication time.
3. **Attestation that survives a restart and a multi-worker deployment.** The
   registry is process memory, so history is withheld after a restart.
4. **Written clarification of the raw bookmaker-price disclosure boundary**
   before any individual price is published through the public API. This is an
   unconfirmed boundary, not a provider prohibition.
5. **A decision on football-data.org**, whose permission request remains
   unanswered.
6. **Explicit CEO authorisation to deploy.**

## Evidence

- `docs/banker-provenance.md` - what the trust boundary does and does not prove.
- `docs/banker-provider-approval.md` - the provider's written approval and its
  boundaries.
- `docs/banker-phase-c2-integration.md` - the integration design, quota budget
  and activation checklist.
- `docs/banker-cross-competition.md` - six-competition aggregation design.
