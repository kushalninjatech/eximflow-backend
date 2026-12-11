# ADR 0745: A tax rate per invoice line (pack-neutral)

Status: accepted, 2026-12-11 (ticket #640; follow-up of #339 / ADR 0396 and #340)

## Context

Government e-invoices carry a per-line indirect-tax rate: India's IRP schema makes
`ItemList.Item.GstRt` mandatory for every supply type, exports without payment included (FORM GST
INV-01); EU VAT, ZATCA and KSeF files carry one too. EximFlow's invoice lines (an invoice's
shipment lines, else its sales order lines, ADR 0396 decision 11) had no rate, so no pack could
draft such a file. The IRP file also needs invoice values in INR, i.e. the invoice's booked FX
rate (ADR 0123).

## Decision

1. **Column `tax_rate_pct NUMERIC(7,4) NULL`** on `shipment_lines` and `sales_order_lines`, with
   CHECK `tax_rate_pct_range` (`IS NULL OR 0..100`). It is the indirect-tax rate (VAT, GST, sales
   tax) that applies to the line's goods in the seller's country, in percent, whether or not tax
   is charged on this invoice. NULL = not stated; 0 = zero-rated or exempt (a stated rate).
   Migration 0849.
2. **Not on quotation or purchase order lines** (no file needs them). A sales order created from a
   quotation leaves the rate NULL.
3. **API, one pack-neutral name:** `tax_rate_pct: Percent | None` (0..100, at most 4 decimals,
   else 422) on `ShipmentLineCreate`/`Update`/`Read`, `SalesOrderLineIn`, `SalesOrderAmendLine`,
   `SalesOrderLineRead`; not on the shared `_PricedLineIn`/`_CostedLineIn`. It is not a cost field:
   everyone who sees the line sees it, and an amendment's version diff shows it.
4. **Copies:** a shipment created from an order with `copy_lines` copies each order line's rate; a
   duplicated shipment copies each source line's rate. Opening-balance imports, returns and the
   quotation-to-order copy leave it NULL.
5. **No tax totals.** EximFlow does not compute tax on invoices (`invoices.total_amount` stays the
   agreed total); pricing, printing and accounting are unchanged. A pack's `build` computes tax
   amounts from rate × value.
6. **Government-file inputs:** `GovFileLine.tax_rate_pct`, `GovFileInput.fx_rate` and
   `GovFileInput.fx_base_currency` (all defaulting to None, so earlier kinds are unchanged). The
   assembler fills the line rate from shipment or order lines and the FX pair from the invoice's
   `booked_fx_rate` / `booked_base_currency` ("1 `currency` = `fx_rate` `fx_base_currency`");
   shipment inputs leave the FX pair None. Kinds may require `lines[].tax_rate_pct` or `fx_rate`.
   `fx_rate` is the rate the invoice was booked at on the invoice date, **not** the CBIC-notified
   customs rate on the shipping-bill date (Customs Act s.14): shipping-bill files must use
   `declaration.exchange_rate`. #677 may add `fx_rate_date`.
7. **The core never checks a rate against a country's list**: a pack's file `check` does (e.g.
   #677 checks the IRP's allowed `GstRt` values). No AI, route, permission or dependency is added.

## Consequences

- Shipment line writes still go only through `ShipmentCoordinator` (`LineAdded`/`LineUpdated`); a
  rate change moves the shipment's version and lists `tax_rate_pct` in `shipment.line_updated`.
- A later ticket may add a default rate per product or HS code, and frontend inputs for the rate.
