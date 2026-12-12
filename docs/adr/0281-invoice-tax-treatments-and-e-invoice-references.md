# 0281 · Invoice tax treatments and e-invoice references

This is the ADR that ADR 0230 calls "0231 (invoice-tax)"; it is written as 0281, the number
reserved for it.

- Status: accepted
- Date: 2026-12-03
- Implements: GLOBAL_PLAN §5.3 (invoice-tax, contract wave), Build Map BM-132 (reopened)
- Extends: ADR 0230 (pack framework v2: `TaxTreatment`, `EInvoiceScheme`, §6 rules), 0102
  (invoice drafts and finalise), 0130 (legal entities), 0119 (tax-id assessment)
- Screens: INV-01, INV-02 (invoice create and edit), PI on sales orders
- Migration: 0352

## Context

Every commercial invoice and proforma is issued under a tax treatment (IN "export under LUT", EU
"intra-Community supply", GB "zero-rated export") and some jurisdictions give the invoice an
e-invoice reference (IN IRN, MY MyInvois id, TR e-Fatura number) obtained from a government portal
or an accredited provider. Pack framework v2 (ADR 0230) put both into the country packs as data.
Until now the invoice carried neither: BM-132 was marked done with no treatment anywhere.

This decision is the contract the finalise checks, legend printing, evidence tasks and e-invoice
scope settings (all wave 1 of E06) and the frontend treatment picker build on.

## Decision

1. **Columns on `invoices`** (migration 0352, all nullable; existing invoices keep none):
   `tax_treatment_code` varchar(48), `tax_treatment` jsonb (the snapshot taken at finalise:
   `{code, name, effect, legal_basis, legend, legend_verbatim, status, sources}`, filled by the
   finalise work), `e_invoice_scheme` varchar(32), `e_invoice_reference` varchar(128),
   `e_invoice_qr` text, `e_invoice_recorded_at` timestamptz. CHECK: a reference always names its
   scheme (`(e_invoice_reference IS NULL) = (e_invoice_scheme IS NULL)`).
2. **The seller's pack** is the invoice's legal entity's country (`invoices.entity_id` →
   `legal_entities.country`; the workspace's default entity if it can't be resolved, never the
   company profile's country), resolved with
   `get_pack`, which narrows the EU pack to the member state. The API names it `seller_pack`: the
   pack's country (`IN`, `DE`), or `_global` when no deep pack covers the country.
3. **Destination** from the seller's view: buyer `parties.country` = seller country → `domestic`;
   both EU member states (`EU_MEMBER_STATES`) and different → `union`; else `abroad`.
   `special_zone` is never inferred; only a person chooses it (by choosing a treatment).
4. **Buyer registered**, per treatment: the buyer party holds a tax id that the buyer's own country
   pack accepts (`assess_tax_id`, not `invalid`) whose type is listed in the treatment's
   `buyer_ids`. The response's top-level `buyer_registered` is true when that holds for any listed
   option.
5. **Options and default** (`app/services/invoice_tax/selection.py`, pure). Options are every
   `kind=tax` treatment of the seller pack in force on the invoice's issue date for its
   `trade_direction`, in pack order; each says `applicable` and, if not, `why_not`
   (`destination` first, then `buyer_registration`). The default is the first applicable option;
   none → `null` (the person picks). Export-control legends (`kind=export_control`) are never
   options; the export-controls work prints them.
6. **A pack that states no tax treatments** answers `pack_states_treatments=false`,
   `treatment_required=false`, `default_code=null`. Empty means "the pack states nothing yet",
   never "no rule" (ADR 0230 §6), so the UI can say so. `treatment_required` is true when the pack
   states treatments and at least one is in force for the invoice's direction, **even when none of
   them is applicable** (then `default_code` is null). Example: an IN export-direction invoice to
   an IN buyer is `domestic`; both IN export treatments say `why_not=destination`, yet the invoice
   still needs a treatment, because a supply to an SEZ unit (`special_zone`) is never inferred and
   only a person chooses it. This is deliberate: the wave-1 finalise check reads
   `treatment_required=true` with `default_code=null` as "a person must choose", shows each
   option's `why_not`, and never picks a non-applicable treatment itself.
7. **Writes.** `POST /invoices` stores the code given (checked) or, when the field is absent, the
   default; `null` stores none. `PATCH /invoices/{id}` (drafts only) takes `tax_treatment_code`,
   checked against the options on the (possibly new) issue date; a code that isn't one is 422
   `tax_treatment_unknown`. A change is audited with the draft edit's audit row (its `changes`
   carry `tax_treatment_code`) and raises `invoice.tax_treatment_changed` (payload `from`, `to`).
   An issued invoice keeps answering 409 `invoice_locked`, as the draft edit always has.
   **A chosen code need not be applicable.** Create and PATCH accept any `kind=tax` treatment in
   force for the direction, including one whose `applicable` is false: `INTRA_EU_SUPPLY`
   (zero-rated) for an FR buyer with no valid VAT id, or for a US buyer, is stored without a
   warning. 422 is only for a code that isn't an option at all. Defaults never pick a
   non-applicable treatment, so nothing is zero-rated wrongly by default; the wave-1 finalise
   checks must re-check applicability (destination and buyer registration, on the invoice as it
   then stands) before they snapshot the treatment.
8. **E-invoice reference.** `PUT /invoices/{id}/e-invoice` (`finance:write`, `If-Match`) records
   `{scheme, reference, qr}` on draft and open invoices (IRN-type references are obtained around
   issue). The scheme must be one of the seller pack's (`e_invoice_scheme_unknown`); the reference
   is trimmed, at most 128 characters and must match the scheme's `reference_pattern` when the
   pack states one (`e_invoice_reference_invalid`). Other statuses answer 409 `e_invoice_locked`
   (a code this ADR adds to the ticket's contract), checked before the version so a repeat with an
   old ETag still says why. A change bumps the
   version, sets `e_invoice_recorded_at`, writes an audit row and `invoice.e_invoice_recorded`.
   **EximFlow records the reference; it never issues, clears or reports an e-invoice** and never
   generates the QR (owner decision 3, GLOBAL_PLAN §5.3).
9. **Reads.** `GET /invoices/{id}/tax-treatments` (`finance:read`) returns the selection; every
   `InvoiceRead`/`InvoiceDetail` carries the six new fields. An option's `evidence` is
   `{documents, rule, due, day_count, end_of_month}`: `due` is the ISO 8601 period (`P3M`,
   `P90D`); `day_count` (`calendar` or `working`) and `end_of_month` (the deadline is the last day
   of the month the period ends in) are added to the contract so a working-day or end-of-month
   deadline isn't shown as a plain period. `rule` keeps the source's words.

## Money

Unchanged. No tax amount is computed: zero-rated and exempt treatments carry no tax; `taxed`
treatments (e.g. IN export on payment of IGST) are recorded as the treatment, and their tax amounts
stay out of scope until a ticket adds tax lines.

## Consequences

- The core never branches on a country (hard rule 9): only pack data decides options and defaults,
  so each E07 pack that adds treatments gets defaults for free.
- The default is chosen without checking the seller's registrations: an IN invoice defaults to
  `EXPORT_LUT` even with no live LUT, and the finalise checks refuse it with the reason, so the
  person sees why instead of silently getting another treatment.
- A treatment chosen on a draft is not re-checked when the issue date or buyer later changes; the
  finalise checks (wave 1) validate it against the snapshot they take.

## Amendment: finalise checks (#60, 2026-12-05)

1. **Where.** `POST /invoices/{id}/finalize` runs the checks after its existing checks (status,
   order, shipment, screening holds) and after applying the `issue_date` it was given, before the
   invoice is numbered. `POST /invoices` with `draft=false` runs the same checks after storing the
   treatment. The pure part is `app/services/invoice_tax/checks.py` (`problems`,
   `treatment_required`, `e_invoice_requirement`, `e_invoice_reference_problem`, `snapshot`); its
   `InvoiceTaxGate` loads the inputs, with the seller pack from `InvoiceTaxService.seller` (the
   same pack the treatment was stamped from). A refusal rolls the whole write back: no number is
   used and no issued invoice is created.
2. **What refuses, in order.** Treatment present (when required, §4) → every
   `required_registrations` code held by the invoice's legal entity, not archived, with
   `valid_from <= issue_date <= valid_to` (open-ended where null; any location of the entity) →
   every `buyer_ids` type on the buyer party, accepted by the **buyer's** country pack
   (`assess_tax_id`, not `invalid`). **A missing e-invoice reference never refuses finalise or
   issued create** (orchestrator decision on #60, 2026-12-05): finalise is what numbers the
   invoice, and every scheme builds its id from that number or issues it with it, so the reference
   can't exist before. A person records it on the open invoice (§8). The pure
   `e_invoice_reference_problem` (`e_invoice_reference_missing` + `scheme`) is kept for the gate
   that refuses to send or share an invoice without its reference (a follow-up ticket).
3. **One 422.** Every unmet condition is returned together: `invoice_tax_requirements_unmet`,
   `details.problems[]` with `kind` `treatment_missing`, `registration_missing`,
   `registration_expired` (+ `valid_to`, the latest end date of that type before the issue date),
   `buyer_id_missing` or `buyer_id_invalid` (+ `value` as stored). A registration that hasn't
   started yet on the issue date is `registration_missing`. Every problem that comes from a
   treatment also carries `fact_status` and `verify`: a `to_verify` rule still refuses and says
   it is a rule to verify (ADR 0230 §6).
4. **Treatment missing.** Only when the seller pack states tax treatments in force on the (final)
   issue date for the invoice's direction, and either a code is stored that is no longer one of
   them (a pack change since the draft: the person picks again) or one of them applies to this
   buyer and destination. A supply none of them covers (a domestic sale, a sale to a buyer in
   another member state without a VAT id) is one the pack states nothing for: it finalises as
   before, with no snapshot, like a pack with no treatments.
5. **Proformas.** A proforma (`kind=proforma`) isn't the supply's tax invoice: the registrations,
   the buyer-id rules and the e-invoice reference attach to the commercial invoice. Issuing a
   proforma runs **no** refusal checks, but still writes the snapshot of its treatment when it
   has one (#66 prints its legend), with `e_invoice: null`.
6. **Destination is not re-checked.** A supply to a special zone is never inferred (§3, §6), so a
   person may issue an `abroad`/`special_zone` treatment to a `domestic` buyer; the finalise
   checks enforce the treatment's stated conditions (registrations, buyer ids), which is where
   buyer registration is re-checked.
7. **Snapshot.** On success `invoices.tax_treatment` =
   `{code, name, effect, legal_basis, legend, legend_verbatim, status, sources, taken_on,
   e_invoice}`; `taken_on` is the tenant's date at issue. `e_invoice` is
   `{"scheme": "IRN", "label": "IRN", "required": true}` when the treatment names a scheme and the
   entity is in scope of it on the issue date (`EInvoicingService.in_scope`, the stated answer),
   else `null`; the label is the seller pack's `reference_label` for the scheme, falling back to
   the scheme code. It is a fact as of issue; whether the reference is recorded yet is read from
   `e_invoice_reference`. The API's `TaxTreatmentSnapshot` keeps the keys of §1 (`taken_on` and
   `e_invoice` are stored, not yet returned).
