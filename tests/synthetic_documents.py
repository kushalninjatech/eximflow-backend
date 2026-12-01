"""Synthetic trade documents for tests: PDFs drawn with reportlab, images with Pillow.

All names, numbers and parties are invented.
"""

from __future__ import annotations

import io
from collections.abc import Sequence

from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

BL_LINES = (
    "BILL OF LADING No. MEDU1234567",
    "Shipper: Meridian Synthetic Exports Pvt. Ltd.",
    "Consignee: Rhein Chemie Synthetic GmbH",
    "Gross weight 12,450.00 KGS",
    "Container MSCU1234567 Seal ML-998877",
)


def pdf(
    pages: Sequence[Sequence[str]] = (BL_LINES,),
    *,
    pagesize: tuple[float, float] = A4,
    rotation: int = 0,
    password: str | None = None,
    font_size: int = 12,
    start_y: float | None = None,
) -> bytes:
    """One page per entry; each line drawn at the left margin, top down."""
    buf = io.BytesIO()
    # invariant: no timestamps or random ids, so the same content gives the same bytes (sha256).
    c = canvas.Canvas(buf, pagesize=pagesize, encrypt=password, invariant=True)
    for lines in pages:
        if rotation:
            c.setPageRotation(rotation)
        c.setFont("Helvetica", font_size)
        y = pagesize[1] - 72 if start_y is None else start_y
        for line in lines:
            c.drawString(72, y, line)
            y -= font_size * 1.8
        c.showPage()
    c.save()
    return buf.getvalue()


def scanned_pdf() -> bytes:
    """A page with only a drawing on it: no text layer."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=True)
    c.rect(72, 600, 300, 100, fill=1)
    c.showPage()
    c.save()
    return buf.getvalue()


def image(fmt: str = "PNG", size: tuple[int, int] = (120, 80), frames: int = 1) -> bytes:
    buf = io.BytesIO()
    first = Image.new("RGB", size, (250, 250, 250))
    if frames > 1:
        rest = [Image.new("RGB", size, (200, 200, 200)) for _ in range(frames - 1)]
        first.save(buf, format=fmt, save_all=True, append_images=rest)
    else:
        first.save(buf, format=fmt)
    return buf.getvalue()
