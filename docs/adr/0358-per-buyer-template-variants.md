# 0358 · Per-buyer template variants: the record, and how compose applies it

- Status: accepted (the record, #302; compose applies it, #311)
- Date: 2026-12-03
- Extends: ADR 0052 (document templates), 0074 (archive, not delete), 0124 (document languages)
- Screens: TPL-03, TPL-02 · Build Map: BM-103

## Context

Buyers insist on their own document details: HS codes per line or not, unit prices on the packing
list, their PO number, totals in words, a declaration in their wording, documents in their
language. Choosing these on every document is slow and error-prone. A per-buyer record states them
once per document type.

## Decision

1. **A buyer variant** is (document type, buyer party) with an optional workspace template, a
   locale, six layout switches, wording by slot and notes. It lives in its own table,
   `template_buyer_variants` (RLS, versioned, archivable). At most one *live* variant exists per
   (tenant, document type, buyer): a partial unique index; a second one is 409 `variant_exists`.
   After archiving, a new one can be created.
2. **Name.** `document_templates.variant` is a *named layout* (e.g. "standard") chosen per
   document. This record is different; code, routes, tables and events say "buyer variant".
3. **Who and what.** The document type must be a compose type; the party must be live and have the
   role `customer` or `consignee` (422 `variant_party_invalid`). `template_id`, when set, is a live
   workspace template of the same type (422 `variant_template_mismatch`). `locale` is `xx` or
   `xx-YY` and one compose has labels for (`catalog.supported`), else 422 `language_unavailable`,
   the code compose uses. Without a locale: the buyer's language, else the workspace's, else the
   catalog default, whichever compose can print first.
4. **Options** are stored in full: `show_hs_codes` (true), `show_net_weight` (true),
   `show_origin_per_line` (false), `show_unit_prices` (false; meant for the packing list),
   `show_buyer_po` (true), `amount_in_words` (false). A write sends any subset; the rest keep their
   default (create) or current value (change).
5. **Wording** slots are `declaration`, `payment_note`, `marks_note`, `footer`: plain text, at most
   2,000 characters. Because this text reaches the Jinja sandbox when compose applies it, any
   template syntax is refused with 422 `variant_wording_invalid`: `{{` and `{%` as the ticket
   says, and `{#` (a Jinja comment opener) as well. Compose must still render wording as data
   (an escaped value), never as template source.
6. **API.** `/api/v1/templates/{doc_type}/variants`: list and read need `trade:read`; create,
   change and archive need `settings:manage` (templates are workspace settings). Create takes
   `Idempotency-Key`; change and archive take `If-Match`. `include_archived` is for workspace
   admins (`records:archived`). Every write is audited and emits `template_buyer_variant.created`,
   `.updated` or `.archived`.

## How compose applies a variant (completed by the next ticket)

Generating a document for a buyer looks up the live variant for (type, buyer). Its options switch
the template's columns and lines, its wording fills the matching slots as escaped text, its locale
sets the document's language unless the request names one, and its template (when set) is the
layout used. An explicit request value always wins over the variant. With no variant, nothing
changes.

## Applying variants (#311)

- **Selection.** In `ComposeService.generate` (and `preview`), after an explicit `template_id` or
  `language` of the request and before the buyer's language hint: the buyer is the shipment's or
  order's customer (else the consignee); an archived buyer's variant is ignored. The variant's
  `template_id` is the explicit template when it is still live and active (otherwise the locale
  decides, never an error); else its `locale` drives `_pick_template` as if requested, when compose
  can print that language for the document type. A request's own language or template wins for
  *template and language*; the variant's switches and wording still apply.
- **Layout.** The six switches become a frozen `LayoutOptions` on `ComposeContext` (defaults =
  what the built-ins always did, so a document without a variant is byte for byte unchanged).
  CI, PL and PI read them; `show_unit_prices` adds the PL's unit price column unless the caller
  may not see costs (the cost-visibility rule wins). A hidden column is not an expected shared
  field, so the agreement check compares data, not layout.
- **Wording** (`buyer_wording`, only the four known slots, trimmed, empty ones dropped) prints as
  escaped text in fixed slots after the pack's declarations and statements; it is never template
  source.
- **Amount in words** is English only (`layout.amount_in_words`): `US DOLLARS ONE HUNDRED FOUR
  THOUSAND AND CENTS FIFTY ONLY`; the minor part always prints (`ZERO` too). Another language
  prints no words and the document records the note `amount_in_words_unavailable`
  (TODO: other languages, E06/E14).
- **Record.** The applied variant is stored in the document's context (`buyer_variant`: id,
  version, notes) and read back as `GeneratedDocumentRead.meta`; no new column.

## Consequences

- One more table to keep in the tenant-isolation inventory (covered by `test_rls_all_tables`).
- Archiving a buyer's party does not archive its variant; compose ignores variants of archived
  buyers (decided in the next ticket).
