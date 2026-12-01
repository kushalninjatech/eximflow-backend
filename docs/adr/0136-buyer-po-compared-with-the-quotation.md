# 0136 · The buyer's purchase order, compared with the quotation

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0023 (commercial arithmetic), 0024 (order machines), 0031 (evidence), 0046
  (document reading), 0080 (switches and manual twins), 0088 (amendments), 0094 (documents as
  records), 0097 (saving inbox attachments)
- Screens: SO-03, SO-02h (API_PLAN §5); Build Map row 63

## Context

A buyer often answers an accepted quotation with its own purchase order, and the PO rarely
repeats the quotation exactly: a lower price, another quantity, a different Incoterm place,
payment terms in other words, documents the quote never mentioned, marking instructions. Shipping
against a PO nobody compared with the offer is how exporters lose money and LC presentations.

## Decision

1. **Captures, not edits of the order.** `buyer_purchase_orders` (+ lines, + differences) hold what
   the PO says, per sales order, as numbered revisions; a new capture (the buyer's revised PO)
   supersedes the current one (one `current` per order, partial unique index). The PO file is a
   document on the sales order — uploaded with `POST /documents`, or an inbox attachment saved to
   the order (ADR 0097); the read model says `upload` or `inbox`.
2. **Two ways to capture, one result.** A person types the terms and lines
   (`POST …/buyer-pos`, the manual twin), or AI reads the PO document
   (`POST …/buyer-pos/extract`, feature `document_reading`, 409 `ai_feature_disabled` when off).
   The reader (`buyer_po_extraction`, fast tier, quarantined, no tools) sees each page as an
   untrusted block and returns every value with a verbatim quote, a page and a confidence. The
   service then, deterministically:
   - locates each quote on the page's stored words (`find_evidence`; no fuzzy matching) and stores
     the page and box, or `found: false` with the confidence halved;
   - validates every value (ISO dates only, plain decimals, ISO 4217, Incoterms 2020, UN/ECE units)
     and drops what fails (`invalid:<field>`, `line_dropped:<n>`);
   - records the run, model, prompt version and a confidence = min(model's, share of values that
     are valid and grounded) — a DB CHECK refuses an AI capture without them (hard rule 5);
   - flags `instructions_in_document` when the reader says the PDF addresses an AI.
   A document that isn't rendered yet is 409 `document_not_ready`; one with no text is 422 (type
   it instead). An AI capture is unreviewed until a person saves it (`PATCH`; an empty body
   confirms as is).
3. **Deterministic comparison** (`app/services/buyer_po_compare.py`, pure) against the quotation
   the order was accepted from — or the order itself when typed in without one — with the order's
   shipment terms and the documents the rule packs plan for it (plus those the enquiry asked for).
   Severity is fixed per rule: different currency, Incoterm, payment method, a price below the
   quote, a line not quoted, another product, units that don't convert → **blocking**; place,
   payment wording, quantity, a quoted line not ordered, the PO's own arithmetic, an earlier ship
   date, prohibited partial shipment/transhipment, unplanned or unknown documents, a PO dated after
   the quotation's validity → **warning**; a higher price, convertible units, position matches,
   marking, a ship date on an order without one → **info**. Lines match by a person's mapping,
   product, the buyer's code = our SKU, description, then position (said so). Money compares
   exactly (`Decimal`, prices at 4 decimals, line amounts rounded once, ADR 0023).
4. **Decisions in the order's history.** Each blocking or warning difference is `accepted` (as in
   the PO) or `rejected` (the buyer is asked to amend; a note is required), with who and when;
   info needs none. Decisions are audited on the sales order
   (`buyer_po.differences.<code>[.line_n]`) with a `sales_order.buyer_po_decided` event. A
   correction re-compares and keeps decisions whose difference has the same fingerprint (code,
   field, both values); differences no longer found become `resolved`. A new capture starts
   undecided — the buyer's new paper is a new commitment.
5. **The gate.** Confirming the sales order (`transitions {to: confirmed}`) is refused while the
   current capture is unreviewed (409 `buyer_po_not_reviewed`) or any blocking/warning difference
   is pending or rejected (409 `buyer_po_differences_open`, with counts). Orders without a captured
   PO confirm as before. Accepting a difference does not change the order: a change of price or
   quantity is an amendment (ADR 0088), a person's separate act.

## Consequences

- `SalesOrderService` takes an optional `confirm_guard`; other confirmation checks (credit limits)
  can join it.
- TODO: an inbound PO filed by intake could queue the reading automatically (while Document
  reading is on); today a person starts it from the order.
- Scanned POs without OCR words are refused for AI reading; vision reading can follow the
  extraction graph's path later.
