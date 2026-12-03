# 0329 · Saudi Arabia country pack: identity, tax ids, FASAH, Arabic records, retention

- Status: accepted
- Date: 2026-12-03
- Implements: #92 (`[PACK-SA]`, epic #8 E07), GLOBAL_PLAN row `pack-gcc-africa` (SA part)
- Extends: ADR 0012 (pack framework), 0068 (retention on deletion), 0078 (registrations),
  0127 (VERIFY register), 0230 (pack framework v2), 0300 (pack tiers)
- Screens: SET-11, SET-13, ONB-02, PTY-03

## Context

Before this change `SA` resolved to `_global`: no VAT number check, no commercial registration,
no FASAH registration, a Saturday–Sunday working week and the generic retention rule. The owner
decided on 2026-12-02 that Saudi Arabia is a Deep pack (epic #8); this is its first ticket. The
SA customs ticket adds declarations, import VAT and duty; the SA tax ticket adds the VAT
treatments, the ZATCA e-invoice scheme and the Arabic tax-invoice rule.

## Decision

1. **`app/packs/sa/`** (`__init__.py`, `pack.py`, `facts.py`) builds `PACK` (code `SA`, SAR,
   fiscal year from January, tariff "GCC Unified Customs Tariff (Saudi schedule)" with 12 digits
   both ways) and the registry lists it after the packs registered before it. The registry
   imports it as `sa as sa_` in a delimited `# --- #92 SA pack` block after the other imports
   (`# isort: split` keeps ruff from merging it), so the shared import line other pack tickets
   edit stays untouched.
2. **Tax ids** (`ChecksumStatus.NONE` for all three: shapes, no published check digits):
   - `VAT` "VAT registration number": `3\d{13}3`, the published e-invoice rule BR-KSA-40/44
     (ZATCA XML Implementation Standard v1.2); printed on trade documents.
   - `CRN` "Commercial registration (CR)": 10 digits; printed on trade documents, because the
     e-invoice carries one seller id and BR-KSA-08 lists the CR first.
   - `UNIFIED_700` "Unified national number (700)": 10 digits starting with 7 (SAMA circular
     42007290); not printed, so a document never shows two seller ids.
3. **Registration `FASAH`** "FASAH customs registration": ZATCA registers a trader on FASAH by
   its CR or ID number and publishes no number format, so the value is free text (as entered).
4. **Facts (ADR 0230), every one `to_verify`** with the source URL, a citation with the access
   date (2026-12-03) and the expert check in `what=`:
   - calendar: Friday–Saturday weekend, holidays from python-holidays (`SA`, Hijri-based Eids);
   - residency: suggested cell `sa-1`; rules `VAT_RECORDS_IN_KINGDOM` (VAT IR art. 66(3): records
     kept in the Kingdom; `records_in_country`) and `PDPL_TRANSFERS` (PDPL art. 29 and the
     Transfer Regulation);
   - document language: `RECORDS` in `ar` (VAT IR art. 66(2));
   - retention `VAT_RECORDS`: 6 years (VAT IR art. 66(1)) over the trade record types.
5. **The start of the VAT retention period.** The law counts 6 years "from the end of the Tax
   Period to which they relate"; `StartEvent` has no "end of tax period" value and the fact types
   belong to epic #7. The row counts from `FILING_DEADLINE`, the due date of the return for the
   period the record relates to: a return falls due only after its period ends, so the count
   never starts before the law's, whatever the period's length or whether it crosses 31 December.
   The note and the verify entry say so. When a `StartEvent` for the tax period exists, the row
   moves to it.
6. **Record types.** Art. 66(1) covers "invoices, books, records and accounting documents" and
   ZATCA's records guideline (§8.2) lists import, export and shipping documents and bank
   statements among them, so the row and `record_retention` use `TRADE_RECORD_TYPES` (ADR 0230 §4,
   "all business/transaction records"). `record_retention` (workspace deletion, ADR 0068) counts
   from the document's issue date, not the end of the tax period, so it is **7 years** (the
   ticket allows "6 or the longest sourced"): 6 years plus one tax period of at most 12 months
   (monthly or quarterly in practice) is never earlier than the law, as the IN pack covers its
   72 months after the annual-return due date with 8 years. It also keeps SA tenants at the
   `_global` 7 years they had before this pack (verify register entry `SA-VAT-RECORDS-RETENTION`).
7. **Left out on purpose** (no primary source read, or another ticket's scope): commercial-books
   retention under the Commercial Book Law, capital-asset and real-estate record periods, the
   tax invoice language rule, VAT treatments, e-invoicing, declarations, import levies, FX and
   incentives, `NoRule` facts.

## Consequences

- `get_pack("SA")`, `GET /country-packs/SA` and the list show Saudi Arabia (tier Basic today);
  `registry.record_retention("SA")` returns the SA rule.
- Party and company VAT, CR and 700 numbers are shape-checked; FASAH is recorded on the company.
- Eleven register entries (`SA-*`) list what an expert must confirm before the facts are signed
  off.
