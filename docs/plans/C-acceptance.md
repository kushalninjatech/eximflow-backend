# Core v1 acceptance: the 13-step AI-off test

Branch `feat/acceptance` (Build 3 wave B). Definition of "core v1 done": CORE_PRODUCT_CHECKLIST §6,
SCOPE_OF_WORK §8. Test: `tests/integration/e2e/test_core_v1_acceptance.py`. Gaps it found and
what became of them: [C-acceptance-gaps.md](C-acceptance-gaps.md).

## Shape

- **Over HTTP only**, on the real stack (Postgres with RLS, RustFS for files, real PDFs when Pango
  is installed), against a workspace that **signs up** through the auth provider's webhook, as
  four people: owner, sales, operations, finance. Each acts within its own role's permissions.
- **AI off**: the owner switches every AI feature off first (`PUT /ai/features/all`). After every
  step the test checks that nothing an AI feature writes exists (`ai_runs`, `llm_calls`,
  `extraction_runs`, `message_analyses`, `requirement_analyses`, `purser_conversations`, audit rows
  by the AI) and step 13 that no record's history has an AI entry.
- **Global**: the same trade (16 t of acetone, USD 20,000 FOB, 30% advance against the proforma,
  70% under a sight LC, a DG cargo in two 20' containers) runs for two exporters:
  - `IN` — an Indian exporter (IN pack) selling to Germany: IEC, GSTIN, AD code and LUT;
    shipping bill + LEO + EGM; IRMs, e-BRC, RoDTEP and IGST refund before the shipment closes.
  - `DE` — a German exporter (the EU pack, the deepest after IN) selling to the US: VAT and EORI;
    an export declaration (MRN) released and exited; the pack has no realisation regime, no
    remittance messages and no export incentive, so step 11 asserts those are **not required**
    (the remittance screen refuses, nothing is pending, the shipment closes once paid) instead of
    skipping. Step 12 asserts the realisation report is not offered.
- **One test per step**, in order, sharing one `Journey` per exporter (module-scoped,
  parametrised); a step whose prerequisite failed is skipped so the first failure is the one to
  read. Work in flight would be `xfail(strict=True)` with its gap id; today nothing is (B3A,
  money-gaps and the fix for the advance on the documents closed every gap, see the gaps doc).

## The steps

| # | Who | What the test does (endpoints) | What it asserts |
|---|---|---|---|
| 1 | owner | Sign-up: `POST /webhooks/clerk` (organization, owner membership); `PUT /ai/features/all`; `PATCH /workspace` (legal name, address, time zone, signatory); `GET /registration-types`, `POST /registrations` (IN: IEC, GSTIN, AD code, LUT with expiry · DE: VAT, EORI); `POST /bank-accounts`; `PUT /workspace/logo`, `/letterhead`; `POST /workspace/invitations` ×3 + membership webhooks | Fiscal year from the pack at sign-up (Apr / Jan) and in the number preview; the pack offers and validates its own registrations and refuses the other country's (IN refuses VAT/EORI, DE refuses IEC/AD code); bank account unmasked for the owner; sales, operations and finance join with their invited roles; invitations accepted |
| 2 | owner | `GET /imports/templates/{parties,products}` → 50 parties and 30 products as XLSX → `POST /imports` → `confirm-mapping` (by hand) → `GET …/rows?status=invalid` → `PATCH …/rows/{n}` ×2 → `confirm` ×2; `PUT /products/{id}/dangerous-goods` | No AI mapping; 49+1 and 29+1 valid/invalid; the unknown country and unknown unit fixed in place; 50 and 30 created, confirming again creates nothing; counterparts arrive with contacts and addresses |
| 2b | sales, operations, finance | The open book through the wizard's open-balance kinds (ADRs 0112-0114), each by its owner: `price_lists`, `open_orders` (sales); `open_shipments`, `open_lcs` (operations); `open_invoices`, `open_realisations` (finance) — template → XLSX → `POST /imports` → `confirm-mapping` → `confirm` (twice) | Every row valid, created once; ageing shows the invoice's USD 2,300 for its buyer; the order has 3,000 kg left; the LC USD 3,300 drawn; IN: the realisation under way (bank advice). EU: the realisation row is refused (`invoice_direction`) — not required |
| 3 | sales | `POST /fx-rates` (finance); `POST /orders/requirements`; `POST …/{id}/draft-quotation`; `PUT /orders/quotations/{id}/cost-sheet`; `POST /documents/generate {QUOTATION}`; `POST /messages` (quotation PDF to the buyer's contact); `POST …/revise`; `PATCH` lines; generate + send v2 | Costed and priced by the sheet in the exporter's currency; the PDF carries the quotation number; the person's send is the approval and waits in the outbox; v1 superseded, v2 sent at USD 20,000 |
| 4 | sales, finance | `POST /orders/quotations/{id}/accept` (buyer PO, mixed terms, 30% advance); `POST /documents` (buyer's PO, type `PO`, on the order); `POST …/issue-proforma` + email; `POST …/transitions {confirmed}`; finance: `POST /invoices {kind: proforma}`, `POST /payments {sales_order_id, proforma_invoice_id}` (ADR 0121); `GET /orders/sales-orders/{id}/money` | Advance USD 6,000 on the order; the PI document carries the PI number; the receipt is held as an advance answering the proforma (paid), USD 6,000 received and remaining on the order |
| 5 | sales, operations | `POST /orders/sales-orders/{id}/purchase-orders`; `POST /documents/generate {SUPPLIER_PO}`; issued + emailed; operations `PATCH` acknowledged + cargo-ready | PO to the quotation's supplier; fulfilment ordered = purchased = balance 16,000 KGM |
| 6 | operations | `POST /orders/sales-orders/{id}/shipments`; `PATCH /shipments/{id}` (forwarder, broker, notify); lines; `POST /letters-of-credit` (by hand, linked to order and shipment) + `PUT …/scrutiny`; booking + `confirm`; 2 containers + contents; `STUFFED`; `PUT /shipments/{id}/packing-list` + `finalize`; `POST …/containers/{id}/vgm` ×2; approvals approved + outbox dispatched; `POST /documents/generate {SI}` + finalize + `POST …/send-shipping-instructions` | FOB defaults; LC linked both ways and its documents mandatory on the checklist; ops track booked → cargo-ready; cut-offs as deadlines; PL totals 17,250 kg; VGM 10,825 kg each; PL and VGM approved; the SI to the forwarder's contact from master data |
| 7 | operations | `POST /documents/generate` CI, DRAFT (bill of exchange), LC_COVER; `GET /documents/{id}/data`; `POST /documents/{id}/finalize` ×3; `POST /documents/{id}/revise {reason}` + finalize; DGD generated; SDS and (EU) REACH confirmation uploaded as received; carrier/importer filings (ENS, ISF) waived with a reason | The PL from step 6 is final and locked; all three `proposed` (the advance is deducted, so the LC amount check passes); CI carries the LC number; all finalised (approvals approved by the person); CI v2 with the reason, v1 locked; nothing outstanding for customs |
| 7b | operations | `GET /generated-documents/{id}/html` for CI, DRAFT, LC_COVER; `GET /discrepancies` | CI prints USD 20,000, less USD 6,000 advance, USD 14,000 due; the bill and the covering letter draw USD 14,000 (never the invoice total; in words too); no LC amount discrepancy (fix F4) |
| 8 | operations | BL draft uploaded (`BL_DRAFT`) → `POST /shipments/{id}/transport-documents` → `approve-draft` → `issue` (with the issued copy); `GET /customs-declaration-types`; `PUT …/customs-job`; `POST /customs-declarations` (IN: shipping bill · DE: export declaration/MRN) + `POST …/events` (IN: LEO, EGM · DE: release, exit); the declaration copy uploaded (`EXPORT_DECL`) and filed on the declaration (`POST /file-links`); `SAILED` | BL approved on the checklist; regulatory track filed → cleared; declaration completed; nothing mandatory outstanding; ops sailed |
| 9 | finance | `POST /bank-submissions` (route LC, the five documents) → `submitted` (FBN) → `POST …/discrepancies` → `PATCH` waived → `forwarded`; `GET /letters-of-credit/{id}/utilisation` | Drawing of USD 14,000 on the LC, USD 700 left within the tolerance |
| 10 | finance | `POST /invoices` (commercial, for the shipment); `POST /advances/{id}/apply`; `POST /payments` (USD 13,965 + USD 35 charges) + allocate; `GET /payments/ageing?group_by=buyer`; bank bill `settled` | **One number**: the invoice record carries the CI's number (fix F3); USD 14,000 outstanding once the advance is applied; paid; the buyer's ageing is zero in USD and in the base currency; money track paid |
| 10b | finance | `GET /orders/sales-orders/{id}/money`; `GET /parties/{id}/statement?currency=USD` | The advance received and applied, nothing held, nothing owed net of advances; the buyer's statement closes at zero |
| 11 | finance, operations | `ARRIVED`, `DELIVERED`; `GET /country-packs/{country}`. IN: `POST /irms` ×2 + `POST /irms/{id}/allocations`; `POST /incentives` (RoDTEP, IGST refund); early close refused; `POST /ebrcs/import` (DGFT JSON); `PATCH /incentives/{id}` claimed → received; `POST /shipments/{id}/transitions {shipment: closed}`. DE: `POST /irms` and `POST /ebrcs/import` refused, no realisations or claims, close | IN: realisation register against the SB; claims eligible; close refused naming the certificate and the claims; e-BRC matched, records complete; money realised, regulatory complete; closed; nothing filed with a government. DE: no realisation or remittance scheme (422 `remittances_not_in_pack`, `certificates_not_in_pack`), regulatory complete after exit, closes once paid |
| 12 | owner | `GET /reports`, `GET /reports/{key}` for order book, export register, receivables ageing, realisation pending (IN); `POST /exports {report, format: xlsx}` → job → `GET /exports/{id}` → the file | The closed trade is on the export register and off the pending lists; the open book of 2b is on them; each XLSX downloads with the report's columns; EU: realisation pending not offered (404) |
| 13 | owner | `GET /audit?subject_type=&subject_id=` for every record the flow touched; `GET /shipments/{id}/timeline`, `…/track-changes`; `GET /documents/{id}/download` → the signed link, fetched from storage, for every document | Every record has a history, by the person who did the work, nothing by AI; the timeline has the packing list, VGM and BL events; the tracks reached booked, sailed, regulatory complete; every one of the ~20 documents downloads (generated ones as real PDFs when Pango is installed) |

## Running it

```bash
EXIMFLOW_REQUIRE_DOCKER=1 DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib \
  uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py      # macOS, real PDFs
ACCEPTANCE_CASES=IN uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py   # one home country (or -k "[IN]")
```

`make test` (the gate) runs it with everything else. Expected: 32 passed + 2 xfailed (16 steps × 2
exporters, plus step 10c per case, a strict xfail until invoice tax E06 #53/#60/#69 lands).
Cases live in `tests/integration/e2e/acceptance/cases/` (one file per home country, #155).
