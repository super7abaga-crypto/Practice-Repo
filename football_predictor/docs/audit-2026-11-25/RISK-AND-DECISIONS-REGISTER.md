# MatchLab - risk and outstanding-decisions register

**Audit date:** 25 November 2026 · **Audited commit:** `d9a0d42`

Severity is the consequence if the risk is realised and left unmanaged, not the
likelihood.

## 1. Risk register

| ID | Risk | Severity | State | Mitigation now | Residual |
|---|---|---|---|---|---|
| R-01 | A price or bookmaker name reaches the public API | High | **Controlled** | allowlist + `RESTRICTED_FIELDS` + settlement schema + 43 tests | A future edit could widen a field; guarded by tests, not by design |
| R-02 | Combined odds published without authority | High | **Controlled** | no flag exists; field absent from every allowlist | Reintroduction needs a code change and a test failure |
| R-03 | Raw-price disclosure treated as permitted | High | **Open, compliance** | documented as unconfirmed, not prohibited | Provider silence respected; no publication occurs |
| R-04 | football-data.org attribution missing in production | High | **Open, compliance** | attribution wording kept prospective | Mandatory attribution is not live; licence position unresolved |
| R-05 | Attestation does not survive restart | Medium | **Open** | fail-closed: pre-restart history withheld and counted | Multi-worker or restart loses history |
| R-06 | No signed provider responses | Medium | **Open** | in-process registry only | A compromised process could attest |
| R-07 | Documents described a contract that no longer exists | Medium | **Resolved in this PR** | contract and status documents corrected | Pending CEO review and merge |
| R-08 | Production is 5 merges behind `main` | Medium | **Open** | `autoDeploy: no` prevents accidental release | Divergence grows; deploy becomes a bigger change |
| R-09 | Free-tier cold start (502 then 200, ~1 min) | Medium | **Open** | none | First visitor after idle sees an error |
| R-10 | Quota exhaustion mid-month | Medium | **Designed, not built** | budget: 12 credits/day, 40 reserve, stop on exhaustion | Not implemented; no provider connected |
| R-11 | PR #5 divergence from `main` | Medium | **Open** | frozen at `2e8fba7` | Rebase cost grows with each merge |
| R-12 | Free-tier Postgres expires after 30 days | Low | **Not applicable yet** | none created | Would bite if a database is created casually |
| R-13 | An accumulator is presented as near-certain | Medium | **Controlled** | no 80-85% claim; independence product labelled unvalidated | Marketing copy could drift |

## 2. Outstanding work, prioritised

### P1 - Blocking a correct public surface

1. **Merge this documentation correction.** It removes the only defect the audit
   found: a contract document that described fields the API no longer returns, and
   a status document five merges out of date. *Type: decision (merge is gated).*

### P2 - Awaiting a CEO decision

2. **Deploy `d9a0d42` to production, or explicitly defer.** The Banker foundation
   is merged, green and undeployed. `/api/banker` would return `state: unavailable`
   with no prices, no provider and no combined odds, so the endpoint and its
   privacy controls are implemented while the live odds product is not
   operational. Deploying changes production from 404 to a live endpoint.
   *Type: decision. Requires explicit authorisation.*
3. **PR #5 - review and merge, or keep frozen.** It carries the ratings rebuild
   that would improve prediction quality, and has been frozen at `2e8fba7` since
   24 November while `main` moved three times. It needs a review decision and it
   carries the unanswered football-data.org licensing question. *Type: decision +
   review.*
4. **Decide the football-data.org position.** The permission request is drafted and
   unsent; no authorised email route exists. Either authorise a route, accept the
   current exposure, or remove the dependency. *Type: decision.*

### P3 - Phase C2, not started and not authorised

5. **Provider integration** (`banker_provider.py`): server-side fetch, key in the
   Render environment, per-leg bookmaker/market/selection/price/timestamp recorded.
   Design exists in `docs/banker-phase-c2-integration.md`. *Type: technical, gated
   on P2 items 2 and 4.*
6. **Quote verification upgrade**: signed provider responses or server-side
   re-verification at publication time, replacing in-process trust. *Type:
   technical.*
7. **Durable attestation**: storage that survives restart and multiple workers.
   Requires a paid managed database (~$6-7/month). *Type: technical + spend
   approval.*
8. **Scheduling**: a daily sweep (designed for 06:17 and 09:17 UTC, 180s timeout,
   max two attempts) with missed days recorded as `no_sweep` and never backfilled.
   *Type: technical + approval to create a scheduled job.*
9. **Optional transparency fields**: per-leg `price_status` and top-level
   `odds_disclosure`. Designed, never implemented. Not required for safety; a
   separate change with its own review. *Type: technical.*

### P4 - Operational and quality

10. Cold-start mitigation: a paid always-on plan ($7/month) or accepting the
    behaviour. *Type: spend decision.*
11. Attribution live in the footer, if football-data.org permission is assumed.
    *Type: technical, gated on item 4.*
12. Keep the negative-proof tests as a permanent gate: any future change that
    reintroduces a price field must fail CI. *Type: technical, already in place.*

## 3. Decisions requiring CEO approval

| # | Decision | Why it is the CEO's |
|---|---|---|
| D-1 | Merge this documentation PR | Merge is explicitly gated |
| D-2 | Deploy `d9a0d42` to Render | Deployment is explicitly gated |
| D-3 | Merge or continue freezing PR #5 | Merge is explicitly gated |
| D-4 | football-data.org: authorise contact, accept exposure, or drop the dependency | Provider communication and licensing risk |
| D-5 | Publish combined accumulator odds | Needs written provider clarification **and** separate approval |
| D-6 | Disclose individual raw bookmaker prices via the public API | Unconfirmed boundary |
| D-7 | Create a provider account and obtain a key | Account creation and credentials are gated |
| D-8 | Any paid resource: always-on compute, managed Postgres | Expenditure is gated |
| D-9 | Create a scheduled job | Job creation is gated |
| D-10 | Approve the two/three-leg rule as product policy | Still proposed, never ratified |

## 4. Technical work that needs no approval to plan, only to ship

| # | Work | Ships as |
|---|---|---|
| T-1 | This documentation correction | docs-only change |
| T-2 | `banker_provider.py` against the existing design | code, gated on D-7 |
| T-3 | Signed-response verification | code, gated on D-7 |
| T-4 | Durable attestation | code + D-8 |
| T-5 | Sweep workflow | code + D-9 |
| T-6 | Review PR #5 | review, gated on D-3 |

## 5. Boundaries observed by the audit and this PR

- No application code, test or data file modified.
- PR #5 not merged, not modified.
- No deployment, no Render change.
- No account, credential, database, scheduled job or paid service.
- No provider connection, no spend, no email.
- Phase C2 not begun.
- No bookmaker price or combined odds published.
