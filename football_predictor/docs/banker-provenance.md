# Banker Of The Day - quote provenance

**Status: Phase C1. Provider disconnected. No real odds anywhere in the system.**

## What the current control is

Quote authenticity is enforced by `banker_verification.AttestationRegistry`: an
in-process, in-memory set of attestations keyed by a SHA-256 hash of
`(fixture_id, selection, bookmaker, canonical 2-dp price, quoted_at)`.

**This is an interim application-level control, not cryptographic provider
authentication.**

Specifically, it is NOT:

- a signature check - nothing is signed and no provider key is verified;
- third-party evidence - it cannot prove to anyone outside this process that a
  price came from a bookmaker;
- tamper-proof - code executing inside the same process could alter the
  registry object;
- durable - it lives in process memory and is empty after every restart.

What it *does* achieve is the ordinary failure mode: a caller can no longer
assert authenticity through data fields. `Quote` carries no verification field,
so `provider_verified=True` raises `TypeError`; a bookmaker name is a label, not
evidence; fields written into a stored record are ignored. Only `attest()`
populates a registry, and nothing in the application calls it, because no
provider adapter exists.

## Why nothing publishes today

`PRODUCTION_REGISTRY` is empty for the life of the process. Every publication
therefore fails the attestation gate and the API reports `no_verified_odds`
rather than inventing a price or an odds band.

## Restart policy (fail closed)

A persisted record is **data, not evidence**. Before a stored record may be
served as published it must clear the same gates a fresh publication clears,
including re-attestation of every leg (`banker_records.revalidate_stored_record`,
applied by `banker_service.partition_history`).

The registry is process memory, so a restart empties it. The policy for that
case is explicit:

- a record whose provenance cannot be re-established is **withheld**, never
  shown as published;
- withheld records are **counted** in `quarantined_records`, so the withholding
  is visible rather than silent;
- `performance` is computed over confirmed records only;
- a corrupt or unparseable history file is withheld, not trusted and not fatal.

The consequence is deliberate and worth stating plainly: **after a restart,
pre-restart history is withheld.** That is the honest position while attestation
is in-memory. Trust must not outlive the evidence for it. Durable attestation is
a Phase C2 requirement, not a Phase C1 gap to paper over.

Covered by tests: `test_genuine_record_loses_trust_after_a_restart`,
`test_persisted_history_is_withheld_not_served_after_a_restart`,
`test_restart_does_not_crash_on_a_corrupt_history_file`.

## Test isolation

The production module contains no test hook, no environment flag and no debug
entry point. `tests/conftest.py` substitutes the registry object for each test,
and `tests/support.py` seeds it. Setting `BANKER_TEST_VERIFICATION=1` in a
production process has no effect: there is no code that reads it.

## Mandatory before Phase C2 can use real odds

1. A **trusted server-side provider integration** that fetches prices itself,
   holds the key in the deployment environment, and records bookmaker, market,
   selection, quoted decimal price and timestamp per leg.
2. A **stronger provenance mechanism** than this registry, at minimum:
   signed provider responses, or server-side re-verification of every leg at
   publication time against a live provider call.
3. Attestation that survives a restart and a multi-worker deployment, which
   process memory cannot provide.
4. Written provider clarification of the outstanding licensing questions before
   any real price is displayed. **Partly satisfied:** The Odds API gave written
   approval on 25 November 2026 (`docs/banker-provider-approval.md`). This does
   **not** cover football-data.org, whose request is still unanswered, and it
   does not authorise connecting the provider or creating a key.
