"""Test-only support. Never imported by application code.

`attest` writes into whichever registry the current test installed, standing in
for the trusted provider adapter that does not exist in Phase C1.
"""

import banker_verification


def attest(attestations):
    banker_verification.PRODUCTION_REGISTRY.attest(attestations)
