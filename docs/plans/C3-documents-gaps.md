# C3 · Documents gaps (B3B documents-gaps)

Branch `feat/documents-gaps` (from `main` 6875a9f). Migration `0063` (down `0057`). ADRs 0124–0125.

## Scope

1. **Core document set complete** (CORE_PRODUCT_CHECKLIST §4.7, Build Map row 97): add the
   beneficiary certificate (`BC`, LC-driven statements) and the shipment advice
   (`SHIPPING_ADVICE`); audit that every core document generates from a shipment's data:
   proforma (sales order), commercial invoice, packing list, SI, VGM, bill of exchange, bank
   covering letter, beneficiary certificate, shipment advice, origin data (COO).
2. **Pack-driven wording**: declarations per country pack with `_global` defaults (India's CGST
   rule 46 export endorsement on invoices).
3. **Consistency view** `GET /shipments/{id}/consistency` (DOC-09, Build Map row 101).
4. **Documents in other languages**: label catalogs, a `language` parameter, English templates
   with no words outside labels; the approach recorded for later waves (ADR 0124).

## Design (ADRs)

- ADR 0124: BC statements from 46A/47A/buyer wording (nothing invented, 409 when empty); shipment
  advice contents; `DocumentDeclaration` in packs; label catalogs, `fill`, language resolution.
- ADR 0125: one shipment matrix (master, booking, documents, transport record, LC, export
  declaration), computed live; cells/flags/decisions; check runs record the same matrix.

## Steps

1. Label catalog + language-aware renderer; rewrite every built-in to labels; English output
   checked byte for byte against renders taken before the change (only `'` → `&#39;` differs).
2. Pack declarations (`_global`, `IN`), resolved into the document data.
3. `BC` and `SHIPPING_ADVICE`: constants, numbering, migration 0063, loader extras, templates,
   sample data, editor locks, enclosures.
4. `language` on generate/preview; revise and edit keep it; exports follow it.
5. Consistency service + endpoint; `POST /shipments/{id}/check-runs` on the same matrix.
6. API_PLAN rows, `make api-coverage`; tests; gate.

## Acceptance

- [x] Every core document generates on a shipment with an LC and on the demo data
      (`tests/integration/e2e/test_documents_gaps_acceptance.py`,
      `tests/integration/demo/test_core_documents_on_demo.py`).
- [x] AI off: shipment with LC → every core document → finalised → the consistency view shows a
      deliberately introduced mismatch (BL draft weight, invoice consignee) → clean after the
      correction (same e2e test).
- [x] BC statements mirror the credit; nothing to certify is 409; shipment advice prints vessel,
      BL, containers, ETD/ETA, values (`test_core_documents_api.py`, `test_certificates.py`).
- [x] Real PDFs of every built-in (`tests/services/compose/test_real_pdfs.py`, WeasyPrint).
- [x] Indian invoices print the GST endorsement (LUT or IGST); a German exporter only the global
      declaration.
- [x] Documents print in the buyer's or a requested language; unknown language 422; revisions
      keep the language; built-ins print no word outside the catalog.
- [x] Consistency view: values, sources, severities, recorded decisions, permissions, cost
      visibility, 404/401, tenant isolation (`test_consistency_api.py`,
      `test_consistency_service.py`, `test_consistency_endpoints.py`).
- [x] Migration 0063 extends the live CHECKs and downgrades only its own values
      (`test_migration_0063.py`).

## Left for later waves

- Non-hazardous declaration and letter of authority to the customs broker (checklist §4.7 P0 set,
  not in this wave's list).
- Catalogs beyond English; amount in words per language; per-tenant label overrides.
- The AI check workflow's collector on the shared matrix; separate certificates per LC clause.
