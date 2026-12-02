# 0124 · The core document set: beneficiary certificate, shipment advice, pack declarations and document languages

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0052 (rendering), 0053 (check and finalize), 0095 (data, finalise, revise; bills),
  0093 (buyer document rules), 0003 (country packs)
- Implements: CORE_PRODUCT_CHECKLIST §4.7 "generate from the record, P0 set"; PRN-04 (pack
  declarations), PRN-10, PRN-11; BUILD_PLAN rows 97 (core document set) and the language part of
  P2-W2 ("designer and languages") as a foundation

## Context

The core set (PI, commercial invoice, packing list, SI, VGM, bill of exchange, bank covering
letter, beneficiary certificate, shipment advice, origin data) lacked the beneficiary certificate
and the shipment advice. The commercial invoice printed one fixed English declaration whatever the
exporter's country, although India requires a GST endorsement on every export invoice. EximFlow is
global from day one: buyers read documents in their own language, but every built-in template had
its English words written into the HTML.

## Decision

1. **Beneficiary certificate (`BC`)** is a generated type (the registry code since 0013; the LC
   parser already types 46A certificate clauses `BC`). Its statements come from master data only
   (`app/services/compose/certificates.py`): the credit's 46A clauses typed `BC`, 47A conditions
   that mention the certificate, and the buyer's document requirement for `BC` (ADR 0093, its
   `wording`, line by line). From an LC clause the words after "certifying / stating / confirming /
   declaring ... that" are kept verbatim and printed as "WE HEREBY CERTIFY THAT <words>." with the
   clause reference ("46A 3") under it; the clause itself is kept in the data (`clause`, never
   editable). Repeated statements print once. A clause that doesn't say what to certify contributes
   nothing, and a certificate with no statement at all is refused (409
   `no_certificate_statements`): nothing is invented. The title follows the credit (certificate,
   statement or declaration). One certificate carries every statement; separate certificates per
   clause are a later variant. Numbering `beneficiary_certificate` (`BC/{fy}/…`).
2. **Shipment advice (`SHIPPING_ADVICE`)** uses the code the LC parser reads from 46A ("copy of
   shipment advice"), added to `document_types` by migration 0063 as "Shipment advice". It prints
   the buyer as addressee, vessel/voyage, carrier, booking, the transport document (master level,
   the most advanced record: number, issue and on-board dates), ports, ETD/ETA, containers and
   seals, packages and weights, the invoice it ships under and its value, the credit's
   shipment-advice clauses verbatim, and — when the buyer insures the main carriage (the
   shipment's `insurance_responsibility`, defaulted from the Incoterm, ADR 0090) — the notice to
   arrange cover (Incoterms® 2020 A10). It needs a booking (409 `no_booking`). Numbering
   `shipment_advice` (`SA/{fy}/…`). The covering letter encloses it as a copy (0 originals, 1 copy).
3. Both go through the one engine: generate, preview, the document check, finalize approvals, the
   data editor (statement text editable and logged; `clause`, `invoice_number`, `invoice_date`
   locked), revise with reason. Neither is a cost document.
4. **Pack declarations.** `CountryPack.document_declarations` holds `DocumentDeclaration`s:
   document types, directions, wording, an optional condition over `DeclarationFacts` (document
   type, direction, payment method, LC present, and the issuing company's registrations live on
   the day — type → number), `{TYPE}` placeholders filled from those registrations (a declaration
   whose registration is missing never applies), and `replaces` to drop a `_global` one. The
   `_global` pack prints the invoice's "true and correct" declaration (its wording is generic, so it
   has a catalog `label` and is translated); India adds the CGST rule 46 export endorsement: "...
   UNDER BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF INTEGRATED TAX (LUT ARN …)" when the
   company holds a live `LUT`, else "... ON PAYMENT OF INTEGRATED TAX" (TODO(verify) the wording
   with a GST practitioner). The resolved declarations are part of the document's data
   (`master.declarations`, not editable: fix the registration instead). Data saved before this ADR
   (`declarations` absent) prints the `_global` ones for its type, so old drafts keep their
   sentence. Registrations count only when the company issues the document itself (not a
   drop-ship shipper's goods). Statutory wording is printed as the law words it, never translated.
5. **Document languages.** Built-in templates hold no language: every word is a key in a label
   catalog (`app/services/compose/catalogs/<language>.yaml`), printed `{{ t.section.key }}`, with
   `{name}` placeholders filled by the `fill` filter in one pass (a value containing `{x}` is never
   re-filled; a placeholder without a value is a render error). `en` is the complete `_global`
   catalog; another language's catalog may hold any subset and falls back to English key by key
   (unknown keys or shapes are refused at load; keys named like dict methods are reserved). The
   sandbox gets `t` and `lang` as environment globals (one cached environment per catalog
   language), so imported macros — and tenant templates written before this ADR — see them. A unit
   test fails the build if a built-in template prints a word outside a label. Data wording built in
   code (bill of exchange tenor/payee/instructions, certificate statements, enclosure names, yes/no
   and VGM method labels, Word/Excel export headers) comes from the same catalog.
   - `POST /documents/generate` and `/preview` take `language`: the workspace's template in that
     language, else the built-in with that catalog, else 422 `language_unavailable` (with the
     available list). An explicit `template_id` in another language is 422 `template_language`.
     Without `language`: the workspace's templates as before (the buyer's language first, then the
     default), else the built-in in the buyer's language, then the workspace's, when there is a
     catalog for it, else English. The language used is stored as the generated document's
     `locale`; editing and revising keep it. `GET /document-templates/builtin` lists `languages`;
     template previews and saves render with the template's locale.
   - Only `en` ships now. Later waves add catalogs as files (a translator works on the YAML; the
     coverage of a catalog is `labels.keys()` minus its own keys), per-language amount-in-words
     (today English), translated pack declarations where the law allows them, and per-tenant label
     overrides (TPL-02 "declarations text") as a catalog layer above the built-in ones.

## Consequences

- English output is unchanged apart from apostrophes being HTML-escaped (`&#39;`); regenerating an
  unchanged document after the upgrade can produce one new version.
- Tenants who copy a built-in now copy label expressions; they may keep them (and get translations)
  or replace them with their own text.
- Indian workspaces' invoices print the GST endorsement; recording the LUT in company setup
  switches it.
