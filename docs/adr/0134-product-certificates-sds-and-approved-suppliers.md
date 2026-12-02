# 0134 · Product certificates and SDS, their coverage on shipment checklists, and approved suppliers

- Status: accepted
- Date: 2026-12-02
- Implements: Build Map rows 50 (product certificates and SDS with expiry) and 51 (approved
  suppliers per product); PRD-03f, PRD-03g
- Extends: ADR 0025 (cost visibility), 0032 and 0093 (required documents), 0074, 0075, 0078
  (registration reminders), 0082

## Decision

1. **Certificates are master data of the product** (`product_certificates`): type (`halal`,
   `kosher`, `gmp`, `iso`, `organic`, `reach_registration`, `fda_registration`, `kc`, `ce`, `sds`,
   `other`), name (defaults to the type's), number, issuer (a party, or the name as printed),
   scope, issue date, validity (`valid_to` may be empty: an SDS is revised, not expired), markets
   (countries or regions such as `EU`, `GCC` where it is accepted; empty = anywhere), SDS revision
   and language, and the file: a document already uploaded (`document_id`, checked in this
   workspace). Status is computed from the dates like company registrations: active, expiring
   (≤ 30 days), expired, not yet valid. The list returns a status **per type** from every live
   certificate (the best one: valid today, then longest-lasting). Writes are audited on the
   product with `product.certificate_*` events; `DELETE` archives. A certificate is a record
   subject (`product_certificate`) so renewal tasks, notes and files live on it.
2. **Expiry reminders** are timers (`product_certificate.expiry`) at 60/30/7/0 days before
   expiry, 09:00 in the workspace's time zone (an expiry already reached reminds at once). Each
   raises a task on the certificate (dedupe key = the timer's) and an
   `product_certificate.expiring`/`expired` event. A changed expiry schedules new timers (dedupe
   keys carry the date) and the old ones find the date changed and do nothing; archiving cancels
   them. Same shape as ADR 0078's registration reminders.
3. **Document types for certificates.** The starter rule packs already ask for `HALAL`,
   `GMP_CERT`, `REACH_CONF`, `KC_CERT` and `SDS`, which the global registry didn't have, so files
   couldn't carry those types. Migration 0071 adds them plus `KOSHER_CERT`, `ISO_CERT`,
   `ORGANIC_CERT`, `FDA_REG`, `CE_DOC` (global, `pack_code = _global`, category regulatory). They
   name destination-market requirements, not one country's government workflow, so they belong
   to the shared registry; destination packs decide when they are required (hard rule 9).
4. **Coverage on the shipment checklist.** A rule (starter pack, the workspace's own pack, or the
   buyer's document rules, ADR 0093) that requires one of those codes shows it on the shipment's
   checklist as usual. `RequirementSync` now also counts **product certificates**: when every goods
   line of the shipment has a product, and every product holds a live certificate of the type valid
   today and accepted in the destination market, the requirement reads as approved, pointing at
   the file of the certificate that expires first. One product without one keeps it missing (a
   document on the shipment still counts as before).
   - The mapping is explicit (`REQUIREMENT_CODES`): only certificates issued for a product or a
     site stand in. Per-consignment certificates (organic certificate of inspection, health,
     phytosanitary) are never satisfied by a product's certificate.
   - Safety data sheets: the starter packs say `SDS`, the document registry `MSDS`; an `sds`
     certificate covers both codes. TODO(verify): align the SDS and MSDS codes in the registry
     and the rule packs.
   - A product certificate is reviewed master data, so it counts as approved. It is checked on
     every read (statuses are computed live), so an expired certificate stops counting the day
     after it expires and the reminders warn before that.
5. **Approved suppliers** (`product_suppliers`): one live row per product and supplier (a party
   with the supplier role; 422 otherwise, 409 for a second row), their code and name for the
   product, last price (unit price + currency + Rec 20 unit, default the product's unit; units must
   convert to the product's, ADR 0082), lead time (0–3650 days), MOQ with unit, approval status
   (`pending`, `approved`, `conditional`, `suspended`, `rejected`) with date and approver (set when
   the status becomes approved or conditional) and **one preferred supplier** per product, which
   must be approved or conditional (409); suspending or rejecting it clears the flag.
   - **Cost visibility (ADR 0025):** the last price is what we pay. Roles that may not see costs
     get it as `null` with `costs_visible: false` and can't set it (403); events never carry it
     (audit entries may, they need `audit:read`). Supplier identity stays visible on the product
     (field-level hiding of supplier identity is P1-W1 platform-access's).
   - **Last price** is the stored one unless a purchase order (issued or later, not cancelled) for
     the product from that supplier is newer; then the order's unit price, currency, unit, date and
     reference are shown (`last_price_source: purchase_order`). One query per page.

## Consequences

- A destination or buyer that asks for a Halal or GMP certificate no longer needs a copy uploaded
  to every shipment when the products' certificates are on file and valid.
- The shipment checklist read does two more small queries (lines, certificates of those products).
