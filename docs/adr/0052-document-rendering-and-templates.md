# 0052 · Document drafting: templates, sandboxed rendering, WeasyPrint, byte-for-byte agreement

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §8.5, §16 M5 ("generated PI/CI/PL agree with master data byte-for-byte
  on all shared fields"); CLAUDE.md rules 3, 6, 8

## Context

Statutory and commercial documents (PI, CI, PL, SI, VGM declaration, CoO application data, DG
declaration data, insurance declaration, LC presentation cover letter) must be rendered from
templates and master data, never free-written by a model, per tenant (their letterhead), as PDF plus
Word/Excel for invoices and packing lists. The brief leaves WeasyPrint vs Gotenberg to an ADR.

## Decision

1. **WeasyPrint 70.0** (BSD-3-Clause; released 2026-09-08, a security release; verified on PyPI and
   the 70.0 docs on 2026-12-01) behind a `PdfRenderer` port (`app/clients/pdf/{base,weasyprint,
   fake,factory}.py`, `PDF_RENDERER=weasyprint|html`). Gotenberg (Apache-2.0, Chromium/LibreOffice
   in a container) was rejected: it is a new infrastructure service (CLAUDE.md asks before adding
   one), adds a network hop and a large image to every cell, and we do not need its office
   conversions (DOCX/XLSX are written natively). WeasyPrint needs Pango >= 1.44 as system
   libraries; the adapter imports it lazily, so the app runs without them, and `html` (dev/test)
   stores HTML drafts. Its URL fetcher refuses everything except inline `data:image/png|jpeg`
   (the logo), raising `FatalURLFetchingError` (a `BaseException` in 70.0), so a template can never
   read files or reach the network. Conversion runs in a worker thread.
2. **Jinja2 3.1.6 in `ImmutableSandboxedEnvironment`**, autoescape on, `StrictUndefined`, no
   `lipsum`/`cycler`, a `DictLoader` with only our partials (`_base.html`, `_macros.html`), source
   ≤ 200k chars, output ≤ 2M chars. Templates receive pre-formatted plain values (`build_view`), so
   they print and never compute. Built-in templates live in `app/services/compose/builtin/`.
3. **Templates per workspace** (`document_templates`: type, variant, locale, Jinja2 source,
   letterhead lines, logo document, version, is_default; at most one default per type and locale).
   Resolution: explicit `template_id`, else the workspace's active template for the type (buyer's
   language first, then default, then `standard`), else the built-in. Admin only
   (`settings:manage`), writes with `If-Match`.
4. **One canonical printed form** (`app/services/compose/formatting.py`): money rounded once, half
   up, to the ISO 4217 minor unit (USD 2, JPY 0, KWD 3) with thousands separators; unit prices keep
   their stored precision (ADR 0023); quantities and weights exact without trailing zeros; ISO
   dates; addresses as stored, country name in capitals.
5. **Byte-for-byte agreement is checked, not hoped for.** Shared values are printed inside
   `data-field="<key>"` elements (macros `m.f` / `m.block`); `agreement.extract_fields` reads them
   back from the HTML (entities decoded, `<br>` = newline) before the PDF step, and
   `check_agreement` compares them with `shared_fields(context)`: consignee, notify, buyer name and
   address, seller, Incoterm + place, ports, currency, line descriptions/HS/quantities/units/unit
   prices/amounts, totals, weights, packages, container numbers/types/seals. This runs (a) on every
   generation (a mismatch is a 409, nothing stored), (b) when a template is saved, against a
   synthetic context (422 listing the fields), and (c) in property tests over hundreds of synthetic
   orders against an independent implementation of the expected strings.
6. **Numbering**: CI `invoice`, PL `packing_list`, and new series for SI, VGM, CoO, DGD, insurance
   and LC presentation; a PI prints the order's PI number (issued by the sales order). A new version
   of a document keeps its number.
7. **Exports**: python-docx 1.2.0 (MIT) and openpyxl 3.1.5 write CI/PL from the stored context
   through the same view; Excel cells hold the printed text, never floats.
8. `LC_COVER` (LC presentation cover letter) is added to the global `document_types` registry by
   migration 0024 so cover letters are stored like other documents.

## Consequences

- Hosts need Pango; CI without it runs the WeasyPrint adapter tests as skips and everything else
  on the HTML renderer. TODO(verify): pin the Debian/Alpine Pango packages in the production image.
- A tenant template that drops or reformats a shared field cannot be saved.
- Rendering is deterministic: the same context renders the same bytes, so regenerating an unchanged
  document returns the existing version.
