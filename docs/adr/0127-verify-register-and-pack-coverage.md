# 0127 · One list of what's unverified, and honest pack depth

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0012 (pack framework), 0105 (pack parameters), 0126 (tracker beyond India);
  hard rule 11

## Context

Facts we couldn't confirm against a primary source are marked in code (`TODO(verify)` notes,
`verified=False` data, `verify` notes on parameters and periods), in ADRs and in runbooks. The
owner needs one list to take to a customs broker, a banker, a tax adviser, a lawyer or an
engineer, and the list must not drift from the code. Separately, the public pack-coverage page
needs to say how deep each country pack goes, and that claim must be honest.

## Decision

1. **Register.** `docs/reference/verify_register.yaml` has one entry per thing to check: id,
   country (a pack's ISO code, `EU`, or `global`), topic, what we assume, where it's used, why it
   matters, the primary source to check, and who checks it (`customs broker`, `banker`,
   `tax adviser`, `lawyer`, `engineer`). Each entry lists its **anchors**: a path glob plus a
   piece of the marked line, or a pack datum's stable key (`pack:IN:programme:ROSCTL`,
   `pack:CN:window:VAT_REBATE:..2025-12-31`, `tariff:IN:adjustment:RODTEP:2026-02-23`...). Lines
   that only describe the convention are listed under `ignore`, each with a reason.
2. **Report.** `scripts/verify_report.py` (`make verify-report`) scans the repository's tracked
   and new files (not `tests/`) for the marker and the packs for unverified data, matches both to
   the register and writes `docs/reference/VERIFY.md`: totals by country and by who checks, then
   one table for regulatory, legal and banking facts and one for technical items, each row with
   the files and data keys it was found in. The report has no date in it, so regenerating it
   changes nothing unless the facts change.
3. **It can't drift.** `tests/scripts/test_verify_report.py` (part of `make check`) fails when a
   marked line or an unverified datum has no entry, when an anchor matches nothing any more (a
   settled item whose entry wasn't removed), when an entry is incomplete, or when `VERIFY.md`
   differs from what the register generates. `make verify-report-check` does the same from the
   command line. Settling an item = fix the code, remove the note, remove the entry, regenerate.
4. **Pack depth per capability** (`app/packs/coverage.py`), computed from each pack's own data,
   never declared by hand: tax ids, tariff, customs declarations, refunds/incentives/reliefs,
   export proceeds (realisation), registrations, record keeping; each `deep` / `standard` /
   `basic` / `none` with the basis in words. Deep means the pack checks or computes (a published
   check digit; tariff-line rates or export policy; declaration schemas; a money programme with a
   claim window, blocker rules and sources; dated realisation periods with a certificate or
   remittance scheme). Standard means national specifics (national tariff digits, named
   declarations, documented programmes, a realisation deadline, own registrations or retention).
   Basic is the generic behaviour. `GET /country-packs` and `GET /country-packs/{code}` return
   `capabilities` for every pack in the same order; EU member states share the EU pack's.

## Consequences

- Other branches that add a marked line must add a register entry (or anchor) and regenerate
  `VERIFY.md`; the test names the exact line to register.
- The pack-coverage page can read `capabilities` directly. Raising a pack's depth means adding
  the data that earns it; a test pins today's table so a change is reviewed as a product claim.
- `make check` covers the register through the test; `make verify-report-check` is there for CI
  jobs that don't run the whole suite.
