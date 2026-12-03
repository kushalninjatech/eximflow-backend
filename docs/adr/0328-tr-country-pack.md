# 0328 · Türkiye country pack: VKN and TCKN, MERSIS, calendar, residency, record retention

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0003 (country packs), 0068 (record retention), 0078 (registrations), 0119 (tax-id
  assessment), 0127 (VERIFY register), 0230 (pack framework v2), 0300 (pack tiers)
- Ticket: #79 (epic #8, E07). Screens: SET-11, SET-13, ONB-02, PTY-03

## Context

`TR` resolved to `_global`, so Turkish companies and parties got no tax-id checks, no retention
rule of their own and no residency guidance. The owner decided on 2026-12-02 that Türkiye is a
Deep pack; this is its first ticket (identity, registrations, calendar, residency, languages,
retention). Customs, KDV treatments, e-Fatura, proceeds and reliefs follow in other TR tickets.

## Decision

1. **`app/packs/tr/`** (`pack.py`, `facts.py`), registered in `app/packs/registry.py`.
   `PACK = CountryPack(code="TR", name="Türkiye", default_currency="TRY",
   fiscal_year_start_month=1)`; tariff "Türk Gümrük Tarife Cetveli (GTİP)", 12 digits both ways
   (to verify). The accounting period is the calendar year unless the Ministry sets a special
   one (VUK art. 174, a pack note).
2. **Tax ids.** `VKN` (Vergi Kimlik Numarası, 10 digits, business, printed on trade documents)
   and `TCKN` (T.C. Kimlik No, 11 digits, first digit never 0, individual, not printed on trade
   documents: nothing sourced says it must be). Both check-digit algorithms come from Annex C of
   the Vergi Denetim Kurulu Başkanlığı "İHD Sahte Belge Kullanımı — SBK Teknik Kılavuzu", read
   on a copy hosted by the Tekirdağ chamber of accountants. The literal test vectors were
   cross-checked against python-stdnum's independent `tr.vkn` and `tr.tckimlik`, and the tests
   compare 500 random bodies of each with a reference transcribed from the guide. **Neither GİB
   nor NVİ publishes them** (NVİ: the TCKN algorithm "is shared with other public
   institutions"), and the guide itself says a failed check must only warn. So both are `ChecksumStatus.UNOFFICIAL`: a wrong check
   digit is a `tax_id_checksum` **warning** and the id is stored as format-checked, never
   refused. A TCKN starting with 0 fails the format (the guide's field rule V-02). A GİB or NVİ
   publication would let an expert flip them to `VERIFIED` (register entry
   `TR-TAX-ID-CHECK-DIGITS`).
3. **Registration `MERSIS`**: 16 digits, no public check digit (Ministry of Trade FAQ).
4. **Retention** (facts, ADR 0230): `VUK_BOOKS_AND_DOCUMENTS`, 5 years, and
   `TTK_COMMERCIAL_RECORDS`, 10 years, both `StartEvent.END_OF_CALENDAR_YEAR` over the trade
   record types. VUK art. 253 says "five years starting from the calendar year following the
   year they relate to": counted from 1 January of the next year, a 2026 record is kept until
   31 December 2031, which is the end of its own calendar year plus five years. TTK art. 82(6)
   starts at the end of the calendar year of the entry or voucher, so a 2026 invoice is kept
   until 31 December 2036. `record_retention` (ADR 0068) must cover the longest, but
   `RecordRetention.retain_until` counts whole years from the issue date and no core code
   evaluates `StartEvent` yet: 10 years would release that invoice on 15 March 2036. So
   `record_retention` is **11 years** from the issue date over the trade record types, which
   always reaches 31 December of the record's year plus ten (a test checks every issue date of
   2026-2028); a document is kept at most one year longer than the law asks. It goes back to 10
   when the core counts from the end of the calendar year.
5. **Calendar**: Saturday and Sunday, python-holidays `TR`. Law 2429 makes Sunday the weekly
   holiday from Saturday 13:00; Saturday as a non-working day is to verify. Ramazan and Kurban
   Bayramı move each year and start at 13:00 on their eves (pack notes).
6. **Residency**: suggested cell `eu-1` (no new cell). One rule, `KVKK_TRANSFERS_ABROAD`, from
   1 June 2024: KVKK art. 9 as rewritten by Law 7499 (adequacy decision, else an appropriate
   safeguard, else an occasional exception); the tenant's duty is to notify a signed standard
   contract to the Authority within five business days.
7. **Document languages**: books and records in Turkish (TTK art. 65(1), VUK art. 215(1)),
   other-language entries allowed alongside. Nothing is stated about trade documents.
8. **Provenance.** Every fact is `to_verify` (TICKET_STANDARD §10) with the mevzuat.gov.tr URL
   it was read on and the access date as its last source (`"accessed 2026-12-03"`), keeping the
   URLs clean for links. Every fact and every item without a provenance field (check digits,
   MERSIS, tariff digits, `record_retention`) has an entry under Turkey in
   `docs/reference/verify_register.yaml`.

## Consequences

- `TR` resolves to its own pack: VKN and TCKN are assessed, MERSIS is a typed registration, and
  a deleted Turkish workspace keeps trade documents 11 years from their date, which covers
  TTK's 10 years from the end of their calendar year.
- A mistyped VKN or TCKN warns instead of blocking until GİB or NVİ publish the algorithm.
- `RecordRetention.retain_until` counts from the issue date, while both Turkish rules count from
  the end of a calendar year. The extra year closes the gap (issued 15 March 2026: released
  15 March 2037, kept by law to 31 December 2036) at the cost of keeping documents up to a year
  longer than required. Counting from the start event is a core change (ADR 0068), outside this
  ticket; the register entry `TR-RECORD-RETENTION` tracks it.
- The pack is Basic overall (tax ids, registrations, retention and residency rows are Deep);
  later TR tickets add customs, KDV, e-Fatura, proceeds and reliefs.
