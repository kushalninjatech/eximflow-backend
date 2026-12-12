# 0327 · CH country pack: UID and VAT number, Passar business partner, Liechtenstein, cell

- Status: accepted
- Date: 2026-12-03
- Implements: GLOBAL_PLAN §6 plan row `pack-ch-tr` (Switzerland identity part); epic #8 (E07),
  ticket #68
- Extends: ADR 0003 (country packs), 0012 (pack framework), 0230 (pack framework v2), 0300 (pack
  tiers)
- Screens: SET-11 (country packs), ONB-02 (company setup), PTY-03 (party identifiers)

## Context

Until now `get_pack("CH")` fell back to `_global`: a Swiss exporter or importer got HS-6 tariff
codes, no validated identifiers and no Swiss rules. The owner decided on 2026-12-02 that
Switzerland is a **Deep** pack (epic #8). Switzerland is not in the EU and its pack must never
resolve to the EU pack. It has no EORI: customs identify companies by the business partner ID
created when they register in the BAZG ePortal for Passar, the new goods traffic system. There is
no Swiss regional cell (`KNOWN_CELLS`, ADR 0069).

## Decision

1. **A `CH` pack in `app/packs/ch/`**, registered in `app/packs/registry.py`. `CH` (any case,
   trimmed) resolves to it; it is not an EU member state, so the EU branch never applies.
2. **Identity** (`app/packs/ch/pack.py`): CHF; fiscal year default January (companies choose
   their business year: the Code of Obligations, Art. 958 para. 3, refers to it without fixing its
   start; the calendar year is common; to verify, `CH-FISCAL-YEAR`); "Swiss customs
   tariff (Tares)", 8 digits for imports and exports (the first six are the HS, the seventh and
   eighth Swiss).
3. **Tax ids**, each with its primary source in the validator's docstring:
   - `UID`: `CHE` + 9 digits, normalised `CHE123456789` (displayed `CHE-123.456.789`). UIDV
     Art. 5: prefix, a random 8-digit number and a check digit. The BFS's commentary names the
     check "Modulo 11" and gives `CHE-999.999.996` as an example, but **the BFS does not publish
     the weights**; they come from the eCH-0097 data standard (§2.4.2: weights 5, 4, 3, 2, 7, 6,
     5, 4; 11 minus the remainder; 0 for remainder 0; a result of 10 is never issued), whose last
     version (5.2.0) is repealed. The ticket allows `ChecksumStatus.VERIFIED` only when the
     BFS/UID register publishes the algorithm, so the check is **`UNOFFICIAL`**: a wrong check
     digit, or a check result of 10, is flagged on the number as a warning, not an error. The
     weights reproduce both published examples and python-stdnum. To verify:
     `CH-UID-CHECK-WEIGHTS`; when the BFS confirms them, the status can become `VERIFIED` and
     mismatches errors.
   - `VAT`: the UID followed by `MWST`, `TVA` or `IVA`, with or without a space, normalised
     `CHE123456789MWST` with the suffix as given (ESTV; UIDV Art. 8). The English `VAT` suffix is
     refused (the ESTV says it is not allowed), as is any other suffix and a bare UID. A unit in
     both the commercial and the VAT register may print both suffixes (`HR/MWST`, `RC/TVA`,
     `RC/IVA`, same language, commercial register first, per the UIDV commentary); that form is
     accepted and keeps only the VAT suffix, so a number copied from such an invoice is not
     refused. The UID check runs on the digits.
4. **Registration `PASSAR_BP`** "Passar business partner ID (BAZG ePortal)": BAZG says the BP ID
   replaces the ZAZ account and that one BP ID exists per UID or BUR ID, but publishes no format,
   so it is free text (trimmed, at most 64 characters), not printed on trade documents, no expiry
   (`CH-PASSAR-BP-ID-FORMAT`).
5. **Facts** (`app/packs/ch/facts.py`, ADR 0230), all `to_verify` with the source URL and its
   access date: the calendar (Saturday and Sunday weekend; python-holidays `CH` with no
   subdivision: only 1 August is federal and the cantons set the other holidays, so a canton is
   set only once a tenant's canton is chosen) and residency. **No numbering or document language
   facts**: ESTV's list of invoice contents (MWST-Info 16 §2.2, Art. 26 MWSTG) names no invoice
   number and no source read sets an invoice language; German, French and Italian are official,
   but no mandate is assumed (`CH-INVOICE-NUMBER`, `CH-INVOICE-LANGUAGE`).
6. **Cell: suggest `eu-1`, add no Swiss cell.** Two residency rules carry the basis: the revised
   FADP's transfer rules (Art. 16, 17, 19; the Federal Council's adequacy list in DPO Annex 1
   includes the EU and EEA states; otherwise FDPIC-recognised clauses or binding corporate rules;
   no rule keeps data in Switzerland; the tenant tells data subjects about the disclosure abroad)
   and the EU's adequacy decision for Switzerland (2000, confirmed under the GDPR in the
   Commission's report of 15 January 2024). Both are to verify by a lawyer
   (`CH-DATA-TRANSFERS`).
7. **Liechtenstein stays on `_global`.** The 1923 customs treaty (SR 0.631.112.514, Art. 1)
   makes Liechtenstein part of the Swiss customs territory, and it shares the VAT territory; the
   ticket allowed routing `LI` to this pack only if a primary source confirms it. Secondary
   sources say Liechtenstein issues its own VAT numbers (not `CHE…MWST`) and sets its own
   holidays, but this is **unconfirmed**: the Liechtenstein tax administration (llv.li) returned
   403. If true, the CH pack would refuse a Liechtenstein company's own VAT number and apply Swiss
   holidays. With no source either way, `LI` is left alone, as the ticket asks
   (`CH-LIECHTENSTEIN`); a Liechtenstein pack, or an `LI` variant of this one, is a later ticket.
8. Passar declarations, duties, VAT treatments and retention belong to the other CH tickets of
   epic #8; the pack states nothing about them yet (ADR 0230: empty means "nothing stated yet").

## Consequences

- Swiss parties and companies get validated UID and VAT numbers and a place to record their
  Passar BP ID; a Swiss workspace sees its pack, calendar and residency notes on SET-11.
- Eight VERIFY register items (`CH-*`) list what an expert still has to confirm.
- The pack is not Deep yet: the customs, tax and retention tickets of epic #8 add the remaining
  rows; the acceptance ticket proves Deep with `tests/packs/deep.py`.
