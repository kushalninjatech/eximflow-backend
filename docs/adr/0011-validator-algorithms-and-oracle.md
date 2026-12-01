# 0011 · Own check-digit implementations, python-stdnum as a test oracle, phonenumbers at runtime

- Status: accepted
- Date: 2026-12-01

## Context

Tax ids, VAT numbers, IBANs and container numbers need check-digit algorithms for ~50 schemes.
`python-stdnum` implements most of them, but it is LGPL-2.1, raises exceptions instead of
returning our `Result`, bundles far more than we need, and for some schemes encodes choices we
don't want (it accepts PAN holder type K, restricts Canadian program accounts to a fixed list and
requires the first 8 USCC characters to be digits, while GB 32100 allows letters there).

## Decision

1. **Runtime:** our own implementations in `app/validators` and `app/packs`, each documenting its
   source (standard, tax-authority spec, OECD TIN sheet). Every algorithm was checked against
   authoritative sources during the build; where only community sources exist the check digit is
   `ChecksumStatus.UNOFFICIAL` and a mismatch is a **warning**, never a block (MX RFC, KR BRN,
   VN MST, ID NPWP, CA BN, ZA VAT). Where no algorithm is published we check the format only and
   say so (`ChecksumStatus.NONE`, plus `TODO(verify)` where the format itself is uncertain).
2. **Tests:** `python-stdnum==2.2` is a **dev-only** dependency used as an independent oracle.
   Differential tests generate thousands of synthetic candidates per scheme and require identical
   verdicts, or "never reject what the oracle accepts" where we are deliberately more lenient
   (BG/CZ/LV/SK personal numbers: format only; SK birth-number remainder rule).
3. **Phone numbers:** `phonenumbers==9.0.44` (Google libphonenumber port, Apache-2.0) at runtime;
   it is a pure data library, not a vendor SDK, and ships type stubs.
4. **Synthetic data only:** test identifiers are random bodies completed with the scheme's own
   algorithm (`tests/packs/synth.py`, `tests/validators/synth.py`); phone tests use
   libphonenumber's reserved example numbers; bank codes in BIC tests are made up.

## Consequences

Upgrading `python-stdnum` can surface algorithm drift in CI rather than in production. LGPL code
never ships in the runtime image.
