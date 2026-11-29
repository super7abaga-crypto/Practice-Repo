# Banker Of The Day - status and traceability

A single place to trace what was decided, what was corrected, what failed, and
what is still open. Newest information at the bottom of each section.

This document records **current state**. The narrative of how each defect was
found and fixed lives in `docs/audit-2026-11-25/PROJECT-HISTORY.md`; the
per-change evidence lives in `docs/audit-2026-11-25/IMPLEMENTATION-REGISTER.md`.

## Branch and PR

| Item | Value |
|---|---|
| `main` | `d9a0d42fe953ea6e0f7f673e8bddb1c9c71db4de` |
| PR #6 | `feature/banker-of-the-day`, **merged** as `54a8ec4` |
| PR #7 | `docs/banker-merge-record`, **merged** as `51eb9c7` |
| PR #8 | `security/banker-public-allowlist`, **merged** as `d9a0d42` |
| PR #5 | `feature/ratings-rebuild`, **open and unmerged** at `2e8fba7` |
| Accepted Phase C1 head | `387014f228baf5495336be226b1253cbef9bac31` |
| History | Append-only. No rebase, squash, amend or rewrite. |
| Deployment | **Not deployed.** Production runs `319938d`. |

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
| `572c851` | PR #7: merge record written into this document |
| `51eb9c7` | Merge commit: PR #7 into `main` |
| `b60db86` | Public response allowlist and restricted-field guard |
| `d8b4948` | Settlement-event schema at write and read boundaries |
| `477567c` | Combined odds permanently withheld; publication flag deleted |
| `1f5ffe8` | Wording corrected in the serializer docstring and the UI |
| `d9a0d42` | Merge commit: PR #8 into `main` |

## Merge record

**PR #6** merged 2026-11-25T20:57:42Z as `54a8ec47e4fafbf9649bdf43035ab3b87073f513`.
Parents `319938d` (previous `main`) and `e6d3ea6` (the merged head). 27 files,
+3623 / -2. CI runs `45699506784` (pull_request) and `45699498039` (push) green
on `e6d3ea6` with 189 tests passing.

**PR #7** merged 2026-11-25T21:02:50Z as
`51eb9c73d77b4ba29589ca7b149a3acea74db32f`. Parents `54a8ec4` and `572c851`.
One file, `docs/banker-status.md`, +51 / -3. CI run `45700210705` green on
`572c851` with 189 tests passing.

**PR #8** merged 2026-11-25T21:38:02Z as
`d9a0d42fe953ea6e0f7f673e8bddb1c9c71db4de`. Parents `51eb9c7` and `1f5ffe8`.
Five files, +678 / -47:

| File | Change |
|---|---|
| `banker_records.py` | +29 / -3 |
| `banker_service.py` | +140 / -36 |
| `tests/test_banker_api.py` | +8 / -4 |
| `tests/test_banker_public_allowlist.py` | +492 / -0 (new) |
| `web/app.js` | +9 / -4 |

CI run `45705725782` green on `1f5ffe8` (232 tests) before merge, and run
`45706132285` green on the merge commit `d9a0d42` (232 tests) after.

All three are normal merge commits. The expected-head SHA guard was used for
PR #7 and PR #8. `387014f` remains an ancestor of `main`.

## 26 Nov 2026 - daily accumulator revision

- **Band replaced.** The published accumulator band is now **2.73-5.86**
  inclusive, replacing 2.00-5.00. Enforced in selection and again at
  publication, so a stored record outside the band cannot be appended.
- **Selection is searched, not assumed.** Every subset of the day's qualifying
  predictions, up to three legs, is priced from genuine quoted decimals, and the
  strongest subset inside the band wins. Fewer legs are preferred, so a leg is
  never added merely to reach a price.
- **Every supported competition is evaluated** unless the caller narrows the
  query, with a 60-second fixture cache so a refresh cannot spend
  football-data.org's ten-per-minute allowance. A competition that fails
  upstream is counted in `competitions_failed` and skipped rather than blanking
  the day.
- **Unqualified days explain themselves.** The strongest predictions travel in
  `candidates` (fixture, selection, model probability only) with a reason code
  that names the actual obstacle, including a new `no_accumulator_in_band` for
  the case where some prices sit below the band and others above it.
- **Unchanged:** combined odds remain absent from the public payload with no
  flag or environment variable able to publish them; no provider is connected;
  no price is ever derived from a probability.

## Automated testing and CI

- **232 tests** across 11 files, all passing, on `d9a0d42`.
- CI is configured in `.github/workflows/ci.yml`: full suite, Python 3.11,
  read-only `contents` permission. It triggers on pull requests targeting `main`
  and on pushes to `main` and `feature/banker-of-the-day`. A push to any other
  branch does not run it, but a pull request from that branch into `main` does.
- Verified GitHub-executed results on the current head: run `45706132285` (push,
  `d9a0d42`) success with 232 passed; run `45705725782` (pull_request,
  `1f5ffe8`) success with 232 passed.
- The suite grew 189 → 232 with PR #8: 43 tests in
  `test_banker_public_allowlist.py`, and one inverted test in `test_banker_api.py`
  that now asserts the absence of a price rather than its presence.
- The 232 figure is a GitHub-executed result on `d9a0d42`, not a local claim.

## Merged versus deployed

These are different things and must not be conflated.

| Exists in `main` | Served in production |
|---|---|
| Banker modules (`banker_odds`, `banker_records`, `banker_selection`, `banker_service`, `banker_verification`) | **No** |
| `GET /api/banker` via the additive `serve.py` adapter | **No** - production returns 404 |
| Public API allowlist and settlement-event protections | **No** |
| Banker card in `web/app.js` | **No** |
| 232 tests and the CI workflow | CI only (GitHub), not the runtime |
| Seven design, provenance and contract documents | Repo only |

Production runs `319938d`, which predates all Banker work. Render has
`autoDeploy: no`, so nothing ships without an explicit deploy. Deployment is
**not authorised**.

## Provider, storage, scheduling and licensing restrictions

**Provider.** The Odds API is disconnected. No account, key, credential or
subscription exists. `quotes_by_fixture` is empty, so every publication is
blocked and no price enters the system.

**Provider permissions.** Commercial website display, derived calculations via
the public API (subject to the API not becoming an alternative odds source) and
daily accumulator publication are approved in writing. Individual raw
bookmaker-price disclosure remains an unconfirmed boundary requiring written
clarification; it is **not** a prohibition. Combined accumulator odds are
withheld and require written clarification **and** separate CEO approval.

**Football-data.org.** Permission request remains unanswered. Silence is not
permission. Attribution wording stays prospective until it is live in production.

**Storage.** No database exists. Attestation is process memory only, so trust does
not survive a restart and pre-restart history is withheld and counted in
`quarantined_records`. Durable storage would need a paid managed Postgres
(~$6-7/month); the free tier expires 30 days after creation.

**Scheduling.** No scheduler and no scheduled job exists. The designed sweep
(06:17 and 09:17 UTC, 180s timeout, at most two attempts, missed days recorded as
`no_sweep` and never backfilled) is a design, not an implementation.

**Quota.** Free plan is 500 credits/month; the design budgets 12 credits/day with a
40-credit reserve, reading `x-requests-remaining` and stopping on
`OUT_OF_USAGE_CREDITS`.

## Decisions

- **Independence product** is not a validated win probability. Computed
  internally, labelled unvalidated, never rendered on the card. Per-leg model
  probabilities stay visible.
- **Reason codes** name the real obstacle. Missing odds are never reported as a
  failed odds-band check; below 2.73 is never merged with above 5.86.
- **Authenticity** comes only from the attestation registry. A bookmaker label or
  a caller-supplied field proves nothing.
- **Persisted history** is revalidated before serving. Fail closed: withheld
  records are counted in `quarantined_records`.
- **Combined price** is recomputed from the attested leg prices before the band
  is applied. A supplied total cannot vouch for itself.
- **Restart policy:** trust does not outlive the evidence for it. Pre-restart
  history is withheld.
- **Public responses** are built from allowlists, with a restricted set applied
  last that wins over any allowlist. See `docs/banker-public-api-contract.md` §2.
- **Combined odds are never published.** There is no flag or environment variable
  that enables publication. Publication requires written provider clarification
  and separate CEO approval.
- **Three permissions, not one:** website odds display, derived-data distribution
  through the public API, and raw-price disclosure through the public API are
  distinct. The first two are approved in writing. The third is open.

## Open items requiring CEO approval

1. Create the provider account and obtain a key.
2. Place the key in the Render environment.
3. Implement `banker_provider.py` against `docs/banker-phase-c2-integration.md`.
4. Deploy anything, anywhere, including the merged Banker foundation.
5. Any decision on football-data.org, whose permission request is unanswered.
6. Publish combined accumulator odds (needs written clarification first).
7. Create a database or a scheduled job, or incur any paid resource.
8. Merge PR #5.

## Outstanding Phase C2 prerequisites

Each remains open; the PR #8 merge satisfies none of them.

1. A **trusted server-side provider integration** that fetches prices itself,
   holds the key in the deployment environment, and records bookmaker, market,
   selection, quoted decimal price and timestamp per leg.
2. A **stronger provenance mechanism** than the in-process registry: signed
   provider responses, or server-side re-verification of every leg at
   publication time.
3. **Attestation that survives a restart and a multi-worker deployment.**
4. **Written clarification of the raw bookmaker-price disclosure boundary**
   before any individual price is published.
5. **A decision on football-data.org.**
6. **Explicit CEO authorisation to deploy.**

## Evidence

- `docs/banker-provenance.md` - what the trust boundary does and does not prove.
- `docs/banker-provider-approval.md` - the provider's written approval and its
  boundaries.
- `docs/banker-phase-c2-integration.md` - the integration design, quota budget
  and activation checklist.
- `docs/banker-public-api-contract.md` - the public contract as implemented, and
  the price-display blocker.
- `docs/banker-cross-competition.md` - six-competition aggregation design.
- `docs/audit-2026-11-25/PROJECT-HISTORY.md` - how each defect was found and fixed.
- `docs/audit-2026-11-25/IMPLEMENTATION-REGISTER.md` - every change and its proof.
- `docs/audit-2026-11-25/RISK-AND-DECISIONS-REGISTER.md` - risks and open decisions.
- `docs/audit-2026-11-25/EXECUTIVE-REPORT.md` - summary and recommendation.
