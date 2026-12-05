# 0454 · US pack: the EAR as its export-control regime, and EEI reporting under the EAR

- Status: accepted
- Date: 2026-12-05
- Implements: #497 (epic #8, E07), Build Map BM-116
- Extends: ADR 0284 (export-control regimes as pack data), 0098 (pack declaration schemas), 0230
  (pack facts with provenance)

## Context

The US pack's EEI schema (#176) checked the $2,500 low-value exemption and licensed lines, but it
used the December 2024 AESTIR Appendix F, had no licence number or licence value on a line, did
not know the 15 CFR 758.1(b) cases that need EEI whatever the value, and added domestic and
foreign origin items of one Schedule B number together. The US pack declared no export-control
regime, so #116's checks never ran for a US seller.

## Decision

**1. The $2,500 test follows 15 CFR 30.37(a): each origin on its own.** The owner chose option C
on #497 (2026-12-05):

> Test domestic-origin and foreign-origin goods under one Schedule B number **separately** (15 CFR
> 30.37(a)), and add an **information note** when they are each $2,500 or less but together
> exceed $2,500.

30.37(a): "Items of domestic and foreign origin under the same commodity classification number
must be reported separately and EEI filing is required when either is over $2,500." Items of one
number and one origin are still summed. `customs.LOW_VALUE_BY_ORIGIN = True` keys the totals by
(Schedule B number, origin); `False` would restore summing (option B). When neither origin is
over but the two together are, the rule adds `eei_optional_combined_over_threshold`: no filing is
required, the user may still file. Declaration issues have only two severities (error and
warning) and the existing "no EEI needed" notice (`eei_not_required`) is a warning, so the note
is a warning too; it never blocks and `eei_required` stays false.

**2. The US pack declares the EAR** (`app/packs/us/export_controls.py`): BIS, the Commerce
Control List (an ECCN such as `5A002` or `3A090.a`), `EAR99` as the not-listed code, the
licence exception and authorisation symbols of Appendix F as general licences, and the verified
Destination Control Statement treatment of `facts.py` as its legend. Per ADR 0284 this switches
#116 on for **every US seller**: each product is classified (an ECCN or EAR99) and each order
line decided before confirmation. That is intended; nothing is decided automatically.

**3. 758.1(b) cases.** Without an ITN:

| Case | Result | Waived by |
|---|---|---|
| (b)(1) destination in Country Group E:1/E:2 (CU, IR, KP, SY) | error `itn_required_ear` | `30.37(y)` only |
| (b)(10) a line with an ECCN other than EAR99 to CN, HK (Note 1), RU, VE | error | `30.39`, `30.40(a)`-`(c)` (758.1(c)(4)) |
| (b)(3) 9x515 and 600-series, except `.y` under C60 (DY6) | error | nothing, the Canada exemption included |
| (b)(9) 0A506 and 0A507, except under C45 (BAG) | error | nothing |
| (b)(9) 0A501, 0A502, 0A505, 0A508 | warning `ear_reporting_check` | (depends on the paragraph) |
| (b)(8) a party on the Unverified List (a person's answer) | error | nothing |
| (b)(6) transshipment via AU/CA/GB, (b)(11) 3A069 to Country Group D | not checked | |

The paragraph-level firearms cases only warn because the EEI's ECCN field holds 5 characters and
the barrel length and ammunition paragraph aren't recorded. (b)(6) and (b)(11) need data the
declaration doesn't hold (the onward route; Country Group D). The Unverified List isn't
screened here (sanctions screening is its own module). These gaps are register entry
`US-EAR-REPORTING-GAPS`. (b)(2), (4), (5) and (7) are covered by the licensed-line rule (any
code other than C33 needs an ITN, the owner decision on #176) and the $2,500 test.

On NLR (C33) lines the ECCN is required to CN, HK, RU and VE (758.1(g)(3); EAR99 satisfies it)
and suggested elsewhere (warning `eccn_if_controlled`, only once the EEI is filed).

**4. Licence authority and value live in line `data`.** Each EEI line takes `licence_number` (the
licence number, or the symbol Appendix F fixes for the code, NLR for C33; a blank is accepted and
the symbol implied) and `licence_value_usd`. Appendix F says which codes need a number
(`licence_number_required`) and which need the value (`licence_value_required`: C30, C67, C80,
S05, S61, S73, S85, S94, T12). `authorisation()` returns what the line reports, for licence
drawdown. The fields live in `customs_declaration_lines.data` (JSONB): no migration.

**5. Sources.** The 15 CFR citations of the US EEI schema move from ecfr.gov to the CFR 2026
edition on govinfo.gov, and Appendix F to its 23 November 2026 edition on cbp.gov. Every datum
stays `to_verify` for the export-compliance sign-off.

## Consequences

- A US seller can't confirm an order until its products are classified and its lines decided.
  Existing tests that confirm a US seller's order need the classification first (the acceptance
  step 04 block and the `export_control_cleared` option of the payments test support).
- No AES filing; the EEI ECCN isn't pre-filled from the product classification yet (follow-up).
