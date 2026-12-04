# 0359 · Certificates of origin: a record per shipment, forms from packs, determination in E06

- Status: accepted
- Date: 2026-12-05
- Extends: ADR 0003 (packs), 0041 (required documents), 0052 (compose), 0071 (status tracks),
  0124 (document set), 0127 (verification register); hard rule 9
- Screens: DOC-14 (certificate of origin drawer), PRN-12 (CoO data sheet) · Build Map: BM-104

## Context

Most letters of credit and many buyers ask for a certificate of origin: a non-preferential one
from a chamber of commerce, or a preferential one under a trade agreement so the buyer pays less
duty. The exporter applies to an issuing body, waits, and then holds a certificate number to quote
everywhere. Compose could already print a `COO` application data sheet, but nothing recorded which
certificate, under which agreement, for which lines, applied when, issued with what number.

## Decision

1. **The record** (migration 0440): `origin_certificates` per shipment (`kind`
   `non_preferential` | `preferential`, `form_code` + `form_name`, `agreement_code` for a
   preferential one, issuing body = a party with role `certifying_body`, exporting and importing
   country, status, application and issue facts, `reason`, `worksheet_ref`) and
   `origin_certificate_lines` (shipment line, `origin_country`, `origin_criterion` for a
   preferential one). Both tenant tables with forced RLS. Certificates are children of the shipment:
   every route goes through the shipment, so a member limited to some legal entities sees only the
   certificates of shipments of those entities (ADR 0130).
2. **Forms come from packs, never from the core** (`app/packs/origin.py`). A pack registers a
   provider for its code: `provider(destination_iso2) -> [OriginFormSpec(code, name, kind,
   agreement_code, issuing_body_kind, verified)]`. `CountryPack` gets no field (the pack framework
   is E06's); `_global` registers the empty default. With no forms listed, any form code with a
   non-empty name is accepted; with forms listed, a code that isn't one of them (for that kind and
   agreement) is 422 `form_unknown`, and a code that is one (matched ignoring case) is stored with
   the pack's own code and name, whatever was typed. No country's forms are written here (E07
   fills them, cited).
3. **Origin is stated, not determined.** Each line's origin defaults from the shipment line, then
   its product; with neither, 422 `origin_country_required` (never guessed from the exporting
   country). The criterion is the agreement's own code, free text up to 10 characters, only on a
   preferential certificate. `worksheet_ref` is a placeholder E06's FTA worksheets (BM-118) fill.
4. **Lifecycle.** `draft -> applied -> issued`; `applied -> rejected` (reason); anything not issued
   `-> cancelled` (reason). Applied stamps the date and application reference; issued needs the
   certificate number and date (not before the application date), may link the uploaded certificate
   (a document of the new type `COO_CERT` filed on this shipment, so the requirement's current
   document is always one of the shipment's), and locks the form and lines (409
   `certificate_issued_locked`). Form and lines change only in `draft` (409
   `certificate_not_draft` otherwise); a cancelled certificate doesn't change
   (409 `certificate_cancelled`). A wrong status is refused before a stale `If-Match`.
5. **Required documents.** An issued certificate counts as an approved `COO` document in the
   requirement statuses (a preferential one also as `COO_PREF`), with the uploaded certificate as
   the current document when linked. The hook sits where `RequirementSync` collects the facts
   statuses come from; issuing re-derives the shipment's tracks through the coordinator (ADR 0071).
6. **The data sheet** (`COO`) prints the shipment's latest certificate that isn't cancelled: kind,
   form, agreement, issuing body, countries, status, application and certificate numbers, and the
   lines with origin (and criterion when preferential). A shipment without one prints exactly as
   before.

## Consequences

- E07 country tickets register their forms (with sources and `verified`), E06 fills
  `worksheet_ref`; neither needs a change here.
- Removing a shipment line a certificate covers is refused by the foreign key (422
  `linked_record`) until the certificate's lines change.
- No e-filing with issuing bodies: a person applies, and records what happened.
