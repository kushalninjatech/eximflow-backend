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
  read. Work still in flight is `xfail(strict=True)` with its reason (B3A, or a gap G-n): the day
  it lands the xfail turns into a failure and the mark comes off.

## The steps

| # | Who | What the test does (endpoints) | What it asserts |
|---|---|---|---|
| 1 | owner | Sign-up: `POST /webhooks/clerk` (organization, owner membership); `PUT /ai/features/all`; `PATCH /workspace` (legal name, address, time zone, signatory); `GET /registration-types`, `POST /registrations` (IN: IEC, GSTIN, AD code, LUT with expiry · DE: VAT, EORI); `POST /bank-accounts`; `PUT /workspace/logo`, `/letterhead`; `POST /workspace/invitations` ×3 + membership webhooks | Fiscal year from the pack at sign-up (Apr / Jan) and in the number preview; the pack offers and validates its own registrations and refuses the other country's (IN refuses VAT/EORI, DE refuses IEC/AD code); bank account unmasked for the owner; sales, operations and finance join with their invited roles; invitations accepted |
| 2 | owner | `GET /imports/templates/{parties,products}` → 50 parties and 30 products as XLSX → `POST /imports` → `confirm-mapping` (by hand) → `GET …/rows?status=invalid` → `PATCH …/rows/{n}` ×2 → `confirm` ×2; `PUT /products/{id}/dangerous-goods` | No AI mapping; 49+1 and 29+1 valid/invalid; the unknown country and unknown unit fixed in place; 50 and 30 created, confirming again creates nothing; counterparts arrive with contacts and addresses |
| 2b | finance | Open balances: `GET /imports/templates/open_invoices`, `POST /imports {kind: open_invoices}` | **xfail B3A** (feat/import-balances) |
| 3 | sales | `POST /fx-rates` (finance); `POST /orders/requirements`; `POST …/{id}/draft-quotation`; `PUT /orders/quotations/{id}/cost-sheet`; `POST /documents/generate {QUOTATION}`; `POST /messages` (quotation PDF to the buyer's contact); `POST …/revise`; `PATCH` lines; generate + send v2 | Costed and priced by the sheet in the exporter's currency; the PDF carries the quotation number; the person's send is the approval and waits in the outbox; v1 superseded, v2 sent at USD 20,000 |
| 4 | sales, finance | `POST /orders/quotations/{id}/accept` (buyer PO, mixed terms, 30% advance); `POST /documents` (buyer's PO, type `PO`, on the order); `POST …/issue-proforma` + email; `POST …/transitions {confirmed}`; finance: `POST /invoices {kind: proforma}`, `POST /payments`, `POST /payments/{id}/allocate` | Advance USD 6,000 on the order; the PI document carries the PI number; the proforma (= PI number) paid by the advance |
| 5 | sales, operations | `POST /orders/sales-orders/{id}/purchase-orders`; `POST /documents/generate {SUPPLIER_PO}`; issued + emailed; operations `PATCH` acknowledged + cargo-ready | PO to the quotation's supplier; fulfilment ordered = purchased = balance 16,000 KGM |
| 6 | operations | `POST /orders/sales-orders/{id}/shipments`; `PATCH /shipments/{id}` (forwarder, broker, notify); lines; `POST /letters-of-credit` (by hand, linked to order and shipment) + `PUT …/scrutiny`; booking + `confirm`; 2 containers + contents; `STUFFED`; `PUT /shipments/{id}/packing-list` + `finalize`; `POST …/containers/{id}/vgm` ×2; approvals approved + outbox dispatched; `POST /documents/generate {SI}` + finalize + `POST …/send-shipping-instructions` | FOB defaults; LC linked both ways and its documents mandatory on the checklist; ops track booked → cargo-ready; cut-offs as deadlines; PL totals 17,250 kg; VGM 10,825 kg each; PL and VGM approved; the SI to the forwarder's contact from master data |
| 7 | operations | `POST /documents/generate` CI, DRAFT (bill of exchange), LC_COVER; `GET /documents/{id}/data`; `POST /discrepancies/{id}/accept` (see G2); `POST /documents/{id}/finalize` ×3; `POST /documents/{id}/revise {reason}` + finalize; DGD generated; SDS and (EU) REACH confirmation uploaded as received; carrier/importer filings (ENS, ISF) waived with a reason | The PL from step 6 is final and locked; CI carries the LC number; all finalised (approvals approved by the person); CI v2 with the reason, v1 locked; nothing outstanding for customs |
| 7b | — | The paid advance deducted on the CI, only the balance drawn on the bill of exchange and covering letter | **xfail gap G2** |
| 8 | operations | BL draft uploaded (`BL_DRAFT`) → `POST /shipments/{id}/transport-documents` → `approve-draft` → `issue` (with the issued copy); `GET /customs-declaration-types`; `PUT …/customs-job`; `POST /customs-declarations` (IN: shipping bill · DE: export declaration/MRN) + `POST …/events` (IN: LEO, EGM · DE: release, exit); the declaration copy uploaded (`EXPORT_DECL`) and filed on the declaration (`POST /file-links`); `SAILED` | BL approved on the checklist; regulatory track filed → cleared; declaration completed; nothing mandatory outstanding; ops sailed |
| 9 | finance | `POST /bank-submissions` (route LC, the five documents) → `submitted` (FBN) → `POST …/discrepancies` → `PATCH` waived → `forwarded`; `GET /letters-of-credit/{id}/utilisation` | Drawing of USD 14,000 on the LC, USD 700 left within the tolerance |
| 10 | finance | `POST /invoices` (commercial, for the shipment); `POST /payments` (USD 13,965 + USD 35 charges) + allocate; the advance moved by hand (see G3); `GET /payments/ageing?group_by=buyer`; bank bill `settled` | **One number**: the invoice record carries the CI's number (fix F3); invoice paid; the buyer's ageing is zero in USD and in the base currency; money track paid |
| 10b | — | The advance applied when the invoice is raised | **xfail gap G3** |
| 11 | finance, operations | `ARRIVED`, `DELIVERED`; `GET /country-packs/{country}`. IN: `POST /irms` ×2 + `POST /irms/{id}/allocations`; `POST /incentives` (RoDTEP, IGST refund); early close refused; `POST /ebrcs/import` (DGFT JSON); `PATCH /incentives/{id}` claimed → received; `POST /shipments/{id}/transitions {shipment: closed}`. DE: `POST /irms` and `POST /ebrcs/import` refused, no realisations or claims, close | IN: realisation register against the SB; claims eligible; close refused naming the certificate and the claims; e-BRC matched, records complete; money realised, regulatory complete; closed; nothing filed with a government. DE: no realisation or remittance scheme (422 `remittances_not_in_pack`, `certificates_not_in_pack`), regulatory complete after exit, closes once paid |
| 12 | owner | `GET /reports`, `GET /reports/{key}` for order book, export register, receivables ageing, realisation pending (IN); `POST /exports {report, format: xlsx}` → job → `GET /exports/{id}` → the file | **xfail B3A** (feat/reports). The closed trade is on the export register and off the pending lists; each XLSX downloads with the report's columns; DE: realisation pending not offered (404) |
| 13 | owner | `GET /audit?subject_type=&subject_id=` for every record the flow touched; `GET /shipments/{id}/timeline`, `…/track-changes`; `GET /documents/{id}/download` → the signed link, fetched from storage, for every document | Every record has a history, by the person who did the work, nothing by AI; the timeline has the packing list, VGM and BL events; the tracks reached booked, sailed, regulatory complete; every one of the ~20 documents downloads (generated ones as real PDFs when Pango is installed) |

## Running it

```bash
EXIMFLOW_REQUIRE_DOCKER=1 DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib \
  uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py      # macOS, real PDFs
uv run pytest -q tests/integration/e2e/test_core_v1_acceptance.py -k IN   # one exporter
```

`make test` (the gate) runs it with everything else. Expected today: every step passes for both
exporters except the strict xfails (2b, 7b, 10b, 12 — eight in all).

## When B3A lands

- `feat/import-balances`: step 2b turns into a failure (XPASS strict) if the kind works as
  written; otherwise adapt the field names to the template, then remove the mark.
- `feat/reports`: step 12 is written against `docs/plans/C7-reports.md` (report keys,
  `POST /exports {report, format}`, `ExportJobs.run`); check the export job's signature (a PDF
  renderer may join it), then remove the mark.

## When money-gaps lands

Steps 7b and 10b turn into failures. Remove their marks and the manual workarounds in steps 7
(accepting the LC amount discrepancy) and 10 (moving the advance from the proforma).
