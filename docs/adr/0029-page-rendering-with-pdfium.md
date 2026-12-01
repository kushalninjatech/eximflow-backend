# 0029 · Page rendering and text layers with PDFium (not PyMuPDF)

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §3.3 (files), §8.2 step 2, ADR 0004

## Context

Every document is shown page by page in the Document review screen, read by vision models, and
matched against quotes for evidence boxes (hard rule 5). That needs page images rendered once and
the embedded text layer with word coordinates. The brief names PyMuPDF. PyMuPDF (2.2, checked
2026-12-01 on PyPI) is dual-licensed **AGPL-3.0 or an Artifex commercial licence**; AGPL's network
clause would apply to a hosted SaaS, so we would need to open our source or buy a licence.

## Decision

1. **pypdfium2 5.15.2** (BSD-3-Clause / Apache-2.0; PDFium itself BSD-3) renders PDF pages and
   reads the text layer. **Pillow 13.0.0** (MIT-CMU) handles PNG/JPEG/TIFF uploads and PNG
   encoding. Both live only in `app/clients/rendering/pdfium.py` behind the `DocumentRenderer`
   port (`base.py`, `fake.py`, `factory.py`; `DOCUMENT_RENDERER=pdfium|fake`). Import-linter forbids
   `pypdfium2` and `PIL` in services, AI and packs and in client interfaces.
2. **Pages are PNG**, rendered at `DOCUMENT_RENDER_DPI` (150) with the longest side capped at
   `DOCUMENT_RENDER_MAX_PX` (5000), stored under
   `tenants/<tenant>/documents/pages/<sha256>/<dpi>dpi/<n>.png`. The key is derived from the file
   hash, so the same bytes are never rasterised twice; a second document with the same file copies
   the first one's page rows.
3. **Word boxes** come from PDFium's per-character "loose" boxes (`get_charbox(i, loose=True)`),
   grouped into words on whitespace, generated line breaks, a jump to a new baseline, or a gap wider
   than a quarter of the glyph height (columns often have no space character). Boxes are normalised
   to the rendered image (0..1, origin top-left), applying the page's crop box and `/Rotate`
   (0/90/180/270, verified against rendered pixels in tests). Stored per page as JSONB
   (`document_pages.words`: `{t, x0, y0, x1, y1, l}` in reading order).
4. **Images** (PNG/JPEG/TIFF) become pages as they are: EXIF orientation applied, converted to RGB
   or greyscale, one page per TIFF frame, no text layer (OCR is a later port, ADR 0004).
5. **Safety:** files are parsed only in the worker, never in the API process. Limits:
   `DOCUMENT_MAX_PAGES` (300), Pillow's decompression-bomb guard at 100 MP (raised as an error, not
   a warning). Corrupt, empty and password-protected files fail with a message safe to show.
   PDFium is not thread-safe, so calls on one document are awaited in sequence.
6. **Where it runs:** Celery task `eximflow.documents.render` on the `ingest` queue, queued by the
   upload request. It opens a short transaction to claim the document, renders with no transaction
   open, then writes pages in a second short transaction. Rendering twice is harmless (pages are
   replaced), so at-least-once delivery is fine.

## Consequences

- PDFium's text extraction is good for digitally generated PDFs. Scans have no words until the OCR
  port lands; evidence on scans stays unboxed (and needs review) until then.
- pypdfium2 ships no type information; a narrow mypy override covers only that module.
- Alternatives considered: pdfplumber (MIT, pdfminer.six) gives word boxes directly but is slower
  and still needs pypdfium2 to render; Poppler (GPL) has the same licence problem as PyMuPDF.
