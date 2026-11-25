# MatchLab - implementation and verification register

**Audit date:** 25 November 2026 · **Audited commit:** `d9a0d42` · **Read-only**

Each row is a delivered unit of work, the commit that carries it, and the evidence
that it works. "Verified" means evidence exists in this audit or in a
GitHub-executed check. No row claims deployment unless production actually serves
it. Current state is summarised in `docs/banker-status.md`.

## 1. Merged and live in production (`319938d`)

| ID | Implementation | Commit | Verified by | Status |
|---|---|---|---|---|
| I-01 | Frontend redesign of the public site | `4e4ec88` | merged, live | **deployed** |
| I-02 | Authentication plus 44px touch targets | `7f302b3` | merged, live | **deployed** |
| I-03 | Reviewer login removed; site public | `8b17df8` | live `/` returns 200, no login | **deployed** |
| I-04 | Champions League ratings coverage | `319938d` | live deploy `dep-dc2qafjrjlhs73dfujeg` | **deployed** |
| I-05 | football-data.org adapter, ratings seed on boot | within `319938d` | `/api/matches` returns 200 | **deployed** |

## 2. Merged into `main` but NOT deployed

| ID | Implementation | Commit | Verified by | Status |
|---|---|---|---|---|
| I-06 | Banker odds normalisation, canonical 2-dp pricing | `00f473c` | `test_banker_odds.py`, 26 tests | merged, not deployed |
| I-07 | Deterministic selection and six reason codes | `16f4607` | `test_banker_selection.py`, 22 tests | merged, not deployed |
| I-08 | Attestation registry replacing caller-supplied trust | `cd8a857` | `test_banker_trust_boundary.py`, 16 tests | merged, not deployed |
| I-09 | Injectable registry; hooks out of production module | `387014f` | isolation tests in `test_banker_trust_boundary.py` | merged, not deployed |
| I-10 | History revalidation, combined price recomputation | `c2d2c7b` | `test_banker_records.py`, 41 tests | merged, not deployed |
| I-11 | `GET /api/banker` adapter in `serve.py` | `54a8ec4` | `test_banker_api.py`, 11 tests | merged, not deployed (prod 404) |
| I-12 | Banker card in the frontend | `54a8ec4` | `test_web.py`, 58 tests | merged, not deployed |
| I-13 | GitHub Actions CI, full suite, Python 3.11 | `a43b6f9` | runs `45698516242`, `45698515569` green on `a43b6f9` | merged, active |
| I-14 | Public response allowlist and restricted-field guard | `b60db86` | 43 tests; reverting fails 7 | merged, not deployed |
| I-15 | Settlement-event schema at write and read boundaries | `d8b4948` | 14 settlement tests; reverting fails 11 | merged, not deployed |
| I-16 | Combined odds permanently withheld; flag deleted | `477567c` | 18 tests fail if publication returns | merged, not deployed |
| I-17 | Wording corrected in docstring and UI | `1f5ffe8` | 232 tests pass; no behavioural change | merged, not deployed |

## 3. Documentation delivered

| ID | Document | Commit | Covers |
|---|---|---|---|
| D-01 | `docs/banker-provenance.md` | `54a8ec4` | what the trust boundary proves; restart policy |
| D-02 | `docs/banker-provider-approval.md` | `db3f328` | written approval, boundaries, quota facts |
| D-03 | `docs/banker-phase-c2-integration.md` | `db3f328` | integration shape, secrets, retries, quota budget |
| D-04 | `docs/banker-public-api-contract.md` | `638a399`, corrected later | contract, allowlists, disclosure blocker |
| D-05 | `docs/banker-cross-competition.md` | `16f4607` | six-competition aggregation design |
| D-06 | `docs/banker-status.md` | `572c851`, corrected later | current state and merge record |
| D-07 | `.github/workflows/ci.yml` | `a43b6f9` | PR + push CI, read-only permissions |
| D-08 | `docs/audit-2026-11-25/*` | this PR | audit history, registers, report |

## 4. Security controls in `main`, and what each proves

| Control | Location | Proves | Does **not** prove |
|---|---|---|---|
| Allowlist projection | `banker_service.py` `_project`, `build_payload` | only named fields can leave | that a named field is safe by construction |
| `RESTRICTED_FIELDS` | `banker_service.py` | restricted keys cannot appear at any depth, even if an allowlist is widened | the intent of a future editor |
| Attestation registry | `banker_verification.py` | a quote was seen by a trusted in-process adapter | provider authenticity or durability |
| Settlement schema | `banker_records.py`, `banker_service.py` | only `at` + `leg_statuses` can be stored or published | that stored history was honest when written |
| No publication switch | absence of any flag | no configuration can publish a price | a future code change |
| Fail-closed restart policy | `banker_service.py` | unverifiable history is withheld and counted | correctness of withheld records |

## 5. Verification evidence

| Check | Command / source | Result |
|---|---|---|
| Suite on `main` | `python3 -m pytest tests/ -q` | 232 passed |
| CI on `d9a0d42` | run `45706132285` | success, 232 passed |
| CI on `1f5ffe8` | run `45705725782` | success, 232 passed |
| Engine identity | `git diff --quiet 319938d origin/main -- <engine files>` | unchanged |
| Production commit | Render API `/services/{id}/deploys` | `319938d`, status live |
| Production contract | `curl /api/banker` | 404 |
| Public site | `curl /` | 200 |
| Cold start | `curl /api/matches` twice | 502 then 200 |

## 6. Not delivered

| Item | Why |
|---|---|
| `banker_provider.py` | no provider account, no key, not authorised |
| Durable attestation / database | requires paid storage and authorisation |
| Scheduled sweep | requires a scheduler and authorisation |
| Any live odds | provider disconnected, `quotes_by_fixture` empty |
| Combined odds publication | blocked on written clarification + CEO approval |
| `price_status` / `odds_disclosure` fields | designed, never implemented |
| PR #5 ratings rebuild | frozen at `2e8fba7` |
| Deployment of `54a8ec4`..`d9a0d42` | requires explicit authorisation |
