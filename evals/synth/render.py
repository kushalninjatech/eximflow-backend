"""Render synthetic documents to PDF in varied layouts and fonts, and degrade a share into scans.

Layouts: `stacked` (one field per line), `two_column` (short fields side by side) and `boxed`
(each field in a ruled box). Fonts: Helvetica, Times, Courier. Long lines wrap between words, so
a quote may span two printed lines (evidence matching handles that). Degraded scans are page images
with noise, skew, blur, low resolution and a stamp, saved as image-only PDFs (no text layer).
"""

from __future__ import annotations

import io
import random
import re
from collections.abc import Sequence

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from evals.synth.documents import SynthDocument

LAYOUTS = ("stacked", "two_column", "boxed")
FONTS = ("Helvetica", "Times-Roman", "Courier")
MARGIN = 40.0
WIDTH, HEIGHT = A4
_PDF_DATE = re.compile(rb"(/(?:CreationDate|ModDate) )\(D:\d{14}Z\)")


class _Page:
    def __init__(self, c: canvas.Canvas, font: str, size: float) -> None:
        self.c = c
        self.font = font
        self.size = size
        self.y = HEIGHT - MARGIN
        self.c.setFont(font, size)

    @property
    def lead(self) -> float:
        return self.size * 1.6

    def need(self, height: float) -> None:
        if self.y - height < MARGIN:
            self.c.showPage()
            self.c.setFont(self.font, self.size)
            self.y = HEIGHT - MARGIN

    def line(self, text: str, x: float = MARGIN, *, width: float | None = None) -> None:
        usable = width or (WIDTH - MARGIN - x)
        for part in simpleSplit(text, self.font, self.size, usable) or [""]:
            self.need(self.lead)
            self.c.drawString(x, self.y, part)
            self.y -= self.lead

    def title(self, text: str) -> None:
        self.need(self.lead * 2)
        self.c.setFont(self.font, self.size + 5)
        self.c.drawCentredString(WIDTH / 2, self.y, text)
        self.c.setFont(self.font, self.size)
        self.y -= self.lead * 2


def _fields(page: _Page, doc: SynthDocument, layout: str) -> None:
    items = [f"{label}: {value}" for label, _, value in doc.fields]
    half = (WIDTH - 2 * MARGIN) / 2 - 10
    if layout == "two_column":
        i = 0
        while i < len(items):
            a = items[i]
            b = items[i + 1] if i + 1 < len(items) else None
            fits = stringWidth(a, page.font, page.size) < half and (
                b is None or stringWidth(b, page.font, page.size) < half
            )
            if fits and b is not None:
                page.need(page.lead)
                page.c.drawString(MARGIN, page.y, a)
                page.c.drawString(MARGIN + half + 20, page.y, b)
                page.y -= page.lead
                i += 2
            else:
                page.line(a)
                i += 1
        return
    for item in items:
        if layout == "boxed":
            lines = simpleSplit(item, page.font, page.size, WIDTH - 2 * MARGIN - 8)
            height = page.lead * len(lines) + 4
            page.need(height + 4)
            page.c.rect(MARGIN - 3, page.y - height + page.lead - 2, WIDTH - 2 * MARGIN + 6, height)
            for part in lines:
                page.c.drawString(MARGIN + 2, page.y, part)
                page.y -= page.lead
            page.y -= 4
        else:
            page.line(item)


def _tables(page: _Page, doc: SynthDocument) -> None:
    usable = WIDTH - 2 * MARGIN
    for table in doc.tables:
        page.y -= page.lead / 2
        headers = [h for h, _ in table.columns]
        widths = [
            max(stringWidth(t, page.font, page.size) for t in [h, *(r[i] for r in table.rows)])
            for i, h in enumerate(headers)
        ]
        gap = 14.0
        if sum(widths) + gap * (len(widths) - 1) > usable:
            page.line("  ".join(headers))
            for row in table.rows:
                page.line("  ".join(row))
            continue
        xs = [MARGIN]
        for w in widths[:-1]:
            xs.append(xs[-1] + w + gap)
        for row in [headers, *table.rows]:
            page.need(page.lead)
            for x, cell in zip(xs, row, strict=True):
                page.c.drawString(x, page.y, cell)
            page.y -= page.lead


def render_pdf(doc: SynthDocument, *, layout: str = "stacked", font: str = "Helvetica") -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=True)
    page = _Page(c, font, 9.0)
    page.title(doc.title)
    _fields(page, doc, layout)
    for tag, _, value in doc.mt_lines:
        page.line(f"{tag}{value}")
    _tables(page, doc)
    if doc.notes:
        page.y -= page.lead
        for note in doc.notes:
            page.line(note)
    c.showPage()
    c.save()
    return buf.getvalue()


def degrade(pdf: bytes, rng: random.Random, *, dpi: int = 110) -> bytes:
    """An image-only PDF that looks scanned: grey, noisy, slightly skewed, blurred, stamped."""
    document = pdfium.PdfDocument(pdf)
    pages: list[Image.Image] = []
    try:
        for i in range(len(document)):
            bitmap = document[i].render(scale=dpi / 72)
            img = bitmap.to_pil().convert("L")
            angle = rng.uniform(-1.5, 1.5)
            img = img.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
            # Seeded speckle (Image.effect_noise is not seedable): the same seed, the same scan.
            noise = Image.frombytes("L", img.size, rng.randbytes(img.width * img.height))
            img = Image.blend(img, noise, rng.uniform(0.06, 0.14))
            if rng.random() < 0.5:
                img = img.filter(ImageFilter.GaussianBlur(radius=rng.uniform(0.3, 0.8)))
            if rng.random() < 0.5:
                small = img.resize((img.width * 2 // 3, img.height * 2 // 3))
                img = small.resize(img.size)
            draw = ImageDraw.Draw(img)
            cx, cy = (
                int(img.width * rng.uniform(0.6, 0.8)),
                int(img.height * rng.uniform(0.75, 0.9)),
            )
            draw.ellipse((cx - 60, cy - 30, cx + 60, cy + 30), outline=90, width=3)
            draw.text((cx - 32, cy - 6), "RECEIVED", fill=90)
            pages.append(img)
    finally:
        document.close()
    out = io.BytesIO()
    pages[0].save(
        out,
        format="PDF",
        resolution=float(dpi),
        save_all=True,
        append_images=pages[1:],
    )
    # Pillow stamps the wall clock; pin it so the same seed gives the same bytes.
    return _PDF_DATE.sub(rb"\1(D:20261201000000Z)", out.getvalue())


def pick_style(rng: random.Random) -> tuple[str, str]:
    return rng.choice(LAYOUTS), rng.choice(FONTS)


def render_lines(lines: Sequence[str]) -> bytes:
    """A plain PDF of lines (prompt-injection samples and other ad-hoc documents)."""
    doc = SynthDocument("OTHER", lines[0] if lines else "")
    doc.notes = list(lines[1:])
    return render_pdf(doc)
