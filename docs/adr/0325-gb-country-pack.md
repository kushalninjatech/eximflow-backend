# 0325 · GB country pack: scope, aliases, cell

- Status: accepted
- Date: 2026-12-03
- Implements: GLOBAL_PLAN §6 plan row `pack-gb` (identity part); epic #8 (E07), ticket #27
- Extends: ADR 0003 (country packs), 0012 (pack framework), 0230 (pack framework v2), 0300 (pack
  tiers)
- Screens: SET-11 (country packs), ONB-02 (company setup), PTY-03 (party identifiers)

## Context

Until now `get_pack("GB")` and `get_pack("UK")` fell back to `_global`: a UK exporter or importer
got HS-6 tariff codes, no validated identifiers and no UK rules. The owner decided on 2026-12-02
that the United Kingdom is a **Deep** pack (epic #8). Northern Ireland is a special
case: under the Windsor Framework it follows EU VAT rules on goods, uses `XI` VAT and EORI
numbers, and the registry already routes `XI` to the EU pack (`eu.for_member_state("XI")`, with
GB-NIR holidays). There is no UK regional cell (`KNOWN_CELLS`, ADR 0069).

## Decision

1. **A `GB` pack in `app/packs/gb/`**, registered in `app/packs/registry.py`. `GB` and the
   existing alias `UK` (any case, trimmed) resolve to it. **`XI` stays in the EU pack**: GB VAT
   and EORI validators accept only GB numbers; an `XI` number is the EU pack's.
2. **Identity** (`app/packs/gb/pack.py`): GBP; fiscal year default April (the corporation tax
   financial year; companies choose their accounting reference date, so the default is to
   verify); UK Global Tariff, 10 digits for imports and 8 for exports.
3. **Tax ids and registrations**, each with its primary source in the validator's docstring:
   - `VAT` VAT registration number: `GB` + 9 digits, 12 for a branch trader, or `GBGD` + 3
     digits for a government department; normalised to `GB` + the national part. HMRC names the
     "modulus 97" check for VAT numbers (VATAFRS2500) but does not publish the weights or the
     9755 series, so the check is `ChecksumStatus.UNOFFICIAL`: a mismatch is a warning on the
     number, not an error. The rule is the one the EU pack applies to `XI` numbers (the same
     digits), cross-checked against python-stdnum. The `GBHA` health-authority form is not
     accepted: HMRC's manual gives health authorities 9-digit numbers (to verify,
     `GB-VAT-HA-NUMBERS`).
   - `CRN` Companies House registration number: 8 characters, digits or a 2-character prefix
     (SC, NI, OC, R0...) and 6 digits. Format only.
   - `UTR` Unique Taxpayer Reference: 10 digits, optionally with a leading or trailing `k`;
     never printed on trade documents. The 13-digit form is to verify (`GB-UTR-13-DIGITS`).
   - Registration `EORI`: `GB` + 12 digits, printed on trade documents, no expiry. The length is
     to verify (`GB-EORI-LENGTH`): HMRC's design pattern hint says "12 or 15 digits".
4. **Facts** (`app/packs/gb/facts.py`, ADR 0230), all `to_verify` with the source URL and its
   access date: the calendar (Saturday and Sunday weekend, python-holidays `GB` with subdivision
   `GB-ENG`; Scotland and Northern Ireland differ), residency, VAT invoice numbering (a unique
   sequential number, no format or length) and the invoice language (any language, with an
   English translation within 30 days of an HMRC request).
5. **Cell: suggest `eu-1`, add no UK cell.** Two residency rules carry the basis: UK GDPR
   transfers (every EEA country has full UK adequacy; no rule keeps data in the UK) and the EU's
   renewed adequacy decisions for the UK (adopted 19 December 2025, until 27 December 2031). Both
   are to verify by a lawyer, including how the Data (Use and Access) Act 2025 changes the
   adequacy test.
6. Customs (declarations, advance filings, customs value), tax treatments, reliefs and retention
   belong to the other GB tickets of epic #8; the pack states nothing about them yet (ADR 0230:
   empty means "nothing stated yet").

## Consequences

- UK parties and companies get validated VAT, EORI, CRN and UTR numbers; a UK workspace sees
  its pack, calendar and residency notes on SET-11.
- Eight VERIFY register items (`GB-*`) list what an expert still has to confirm.
- The pack is not Deep yet: the customs, tax and retention tickets of epic #8 add the remaining
  rows; the acceptance ticket proves Deep with `tests/packs/deep.py`.
