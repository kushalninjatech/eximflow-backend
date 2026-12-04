"""`merge_pdfs` on the rendering port (ADR 0357): the real PDFium adapter on synthetic PDFs (page
count, order, text layer kept) and the fake."""

from __future__ import annotations

import pypdfium2 as pdfium
import pytest

from app.clients.rendering.base import DocumentRenderer, RenderError
from app.clients.rendering.fake import BROKEN_MARKER, FakeRenderer, split_merged
from app.clients.rendering.pdfium import PdfiumRenderer
from tests.synthetic_documents import pdf


def page_texts(data: bytes) -> list[str]:
    doc = pdfium.PdfDocument(data)
    try:
        texts = []
        for i in range(len(doc)):
            page = doc[i]
            textpage = page.get_textpage()
            texts.append(textpage.get_text_range().strip())
            textpage.close()
            page.close()
        return texts
    finally:
        doc.close()


async def test_ac6_merge_pdfs_real_and_fake() -> None:
    first = pdf([["Invoice page 1"], ["Invoice page 2"]])
    second = pdf([["Packing list page 1"]])
    third = pdf([["Bill of lading page 1"], ["Bill of lading page 2"], ["BL page 3"]])

    real: DocumentRenderer = PdfiumRenderer()
    merged = await real.merge_pdfs([first, second, third])
    assert merged.startswith(b"%PDF")
    # Page count is the sum, and the pages come in the order of the files, then of their pages.
    assert page_texts(merged) == [
        "Invoice page 1",
        "Invoice page 2",
        "Packing list page 1",
        "Bill of lading page 1",
        "Bill of lading page 2",
        "BL page 3",
    ]
    # Another order gives another document.
    reordered = await real.merge_pdfs([third, first])
    assert page_texts(reordered)[0] == "Bill of lading page 1"
    assert len(page_texts(reordered)) == 5

    fake: DocumentRenderer = FakeRenderer()
    joined = await fake.merge_pdfs([first, second, third])
    assert split_merged(joined) == [first, second, third]


async def test_merging_one_file_keeps_its_pages() -> None:
    only = pdf([["One"], ["Two"]])
    assert page_texts(await PdfiumRenderer().merge_pdfs([only])) == ["One", "Two"]


@pytest.mark.parametrize("renderer", [PdfiumRenderer(), FakeRenderer()], ids=["pdfium", "fake"])
async def test_nothing_to_merge_is_a_render_error(renderer: DocumentRenderer) -> None:
    with pytest.raises(RenderError, match="nothing to merge"):
        await renderer.merge_pdfs([])


async def test_a_file_that_isnt_a_pdf_is_a_safe_render_error() -> None:
    with pytest.raises(RenderError, match="couldn't read this file"):
        await PdfiumRenderer().merge_pdfs([pdf(), b"not a pdf at all"])
    with pytest.raises(RenderError, match="couldn't read this file"):
        await FakeRenderer().merge_pdfs([pdf(), BROKEN_MARKER])


async def test_a_password_protected_pdf_is_refused() -> None:
    with pytest.raises(RenderError, match="password"):
        await PdfiumRenderer().merge_pdfs([pdf(password="synthetic-secret")])


def test_split_merged_refuses_other_bytes() -> None:
    with pytest.raises(ValueError, match="not a fake merge"):
        split_merged(b"%PDF-1.7")


@pytest.mark.parametrize("renderer", [PdfiumRenderer(), FakeRenderer()], ids=["pdfium", "fake"])
@pytest.mark.parametrize("junk", [b"not a pdf at all", b"", b"PK\x03\x04 zip"])
async def test_the_fake_refuses_what_pdfium_refuses(
    renderer: DocumentRenderer, junk: bytes
) -> None:
    """Local runs (`DOCUMENT_RENDERER=fake`) never store a merge of files PDFium can't read."""
    with pytest.raises(RenderError, match="couldn't read this file"):
        await renderer.merge_pdfs([pdf(), junk])


async def test_the_fake_merge_reads_as_a_pdf() -> None:
    merged = await FakeRenderer().merge_pdfs([pdf(), pdf()])
    assert merged.startswith(b"%PDF-")
    assert split_merged(merged) == [pdf(), pdf()]
