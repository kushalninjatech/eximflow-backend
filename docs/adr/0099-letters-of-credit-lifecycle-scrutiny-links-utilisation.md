# 0099 · Letters of credit: by hand, edits, lifecycle, scrutiny, links and utilisation

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0034 (MT700/MT707 parsing, amendments)
- Screens: LC-01…06 (API_PLAN §9)

## Decision

1. **Create by hand or from MT700.** `POST /letters-of-credit` takes either `mt700` (parsed as
   before, ADR 0034) or the structured MT700-shaped fields (`lc_number`, `expiry_date`,
   `currency`, `amount` required; 46A/47A as text, split into clauses by the same parser). Never
   both (422). A hand-entered LC has no `raw_text` (now nullable); `source` says `mt700` or
   `manual`.
2. **Edit** (`PATCH`, `If-Match`): every term field; 46A/47A changes re-split the clauses. A
   changed LC number must stay unique (409). An LC that is closed, cancelled or expired refuses
   every write (409 `lc_closed`): edits, links, scrutiny, amendments, drawings.
3. **Lifecycle** (`POST …/transitions {to, reason}`, `If-Match`), a pure machine
   (`app/rules/lc/lifecycle.py`): review moves among `draft_received`, `received`,
   `under_review`, `amendment_requested`, `accepted`, `utilized`; ends `closed`, `cancelled`,
   `expired`. Cancelling needs a reason and is refused while a drawing is live (409
   `has_dependents`, the bank submissions); closing is refused while a drawing is open (submitted,
   forwarded or accepted); `expired` only after the expiry date; an expired LC can still be closed.
4. **Scrutiny** (`GET/PUT …/scrutiny`, its own ETag `scrutiny_version`). Clauses are the header
   tags the LC has (32B, 39A, 31D, 44C/44D, 43P, 43T, 44A/44E/44F/44B, 45A, 48, 49, 71D, 41a, 42C)
   plus one per 46A document and 47A condition (`46A.1`, `47A.2`). A decision is `ok`, `amend`
   (with the wording we want, for the amendment request LC-04) or `accept_risk`, with a comment;
   `PUT` replaces the whole set (clauses left out return to pending). Each decision keeps the
   clause text it was made on; when the clause changes (an edit, an accepted amendment) the
   decision is shown `stale` and counts as pending. Deterministic flags help the reviewer: soft
   clauses (ADR 0034), a presentation period under 21 days (UCP 600 art. 14(c)), a window between
   the latest shipment date and expiry shorter than the presentation period, dates already past.
5. **Links** (`POST …/links {subject_type: sales_order | shipment, subject_id}`,
   `DELETE …/links/{link_id}`): many-to-many (`lc_links`, archived on unlink, one live link per
   record). Linking a shipment whose `lc_id` is empty sets it through the `ShipmentCoordinator`
   (`DetailsUpdated`), so document checks and compose use the LC; unlinking clears it the same
   way. Unlinking a shipment that a live drawing under this LC covers is 409 `has_dependents`. The
   create body's `shipment_id`/`sales_order_id` become links too.
6. **Utilisation** (`GET …/utilisation`): amount, tolerance (39A), maximum (amount × (1 + plus)),
   minimum for a full drawing (amount × (1 − minus); with no 39A and partial shipments not
   allowed, UCP 600 art. 30(c)'s 5 % less), drawings (bank submissions under the LC with status,
   dates and amount), drawn (submitted, forwarded, accepted, settled), settled, balance
   (maximum − drawn), linked orders and shipments, and countdowns (days to expiry and to the latest
   shipment date). The register (LC-01) shows utilised, balance and days left per row from one
   aggregate query per page.

UCP 600 texts were checked against the ICC Digital Library (articles 6(e), 14(b)/(c), 16, 29(a),
30) on 2026-12-01.
