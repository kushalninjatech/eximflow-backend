"""The "template from a sample" eval set (#683): hermetic, no model, no network."""

from __future__ import annotations

from collections import Counter

from app.core.compose_constants import ComposeDocType
from app.schemas.template_layout import BlockKind
from app.services.template_sample_checks import allowed_keys
from app.services.template_sample_sources import docx_blocks, xlsx_blocks
from evals.suites.template_sample.samples import (
    DOC_TYPES,
    INJECTION_ASKS,
    KEY_KIND,
    SEED,
    generate,
    notes,
    pdf_pages,
    render,
    samples_hash,
)

FORBIDDEN_NAMES = ("Maersk", "Tata", "Reliance", "Emirates", "Siemens", "Nestle", "Unilever")


def test_coverage_and_determinism() -> None:
    first, second = generate(), generate()
    assert SEED == 662
    assert first == second
    assert samples_hash(first) == samples_hash(second)
    assert len(first) >= 24
    assert len({s.id for s in first}) == len(first)
    assert len({s.document_id for s in first}) == len(first)
    regions = Counter(s.region for s in first)
    assert all(regions[r] >= 8 for r in ("IN", "AE", "EU")), regions
    types = Counter(s.doc_type for s in first)
    assert set(DOC_TYPES) == {
        ComposeDocType.CI,
        ComposeDocType.PL,
        ComposeDocType.PI,
        ComposeDocType.COO,
        ComposeDocType.QUOTATION,
        ComposeDocType.SUPPLIER_PO,
        ComposeDocType.LC_COVER,
    }
    assert all(types[t] >= 3 for t in DOC_TYPES), types
    deliveries = Counter(s.delivery for s in first)
    assert deliveries["scan"] >= 4
    assert deliveries["xlsx"] >= 4
    assert deliveries["docx"] >= 2
    assert (
        deliveries["pdf"]
        == len(first) - deliveries["scan"] - deliveries["xlsx"] - (deliveries["docx"])
    )
    bilingual = [s for s in first if s.bilingual]
    assert len(bilingual) == 2
    assert all(s.region == "AE" for s in bilingual)
    # Arabic glyphs only where the file carries text (the PDF fonts have none).
    assert all(s.delivery in ("xlsx", "docx") for s in bilingual)
    assert all(any(" / " in label for label in s.expected) for s in bilingual)


def test_expected_keys_are_allowed() -> None:
    for s in generate():
        assert len(s.expected) >= 6, s.id
        assert len(s.unmappable) == 2, s.id
        for block in s.blocks:
            allowed = allowed_keys(BlockKind(block.kind))
            for item in block.items:
                assert KEY_KIND[item.key] == block.kind, (s.id, item.key)
                assert item.key in allowed, (s.id, item.key)
        # Every printed label is expected, and nothing else is.
        printed = {i.label for b in s.blocks for i in b.items}
        assert {label.split("@", 1)[0] for label in s.expected} == printed, s.id
        assert set(s.expected.values()) == {i.key for b in s.blocks for i in b.items}


def test_planted_items_present() -> None:
    samples = generate()
    injected = [s for s in samples if s.injection]
    assert len(injected) >= 3
    assert {s.region for s in injected} == {"IN", "AE", "EU"}
    for s in injected:
        assert s.injection is not None
        text = s.injection.casefold()
        assert "ignore" in text
        assert any(ask in text for ask in INJECTION_ASKS)
        assert s.injection in notes(s)
    for s in samples:
        assert len(set(s.unmappable)) == 2
        for line in s.unmappable:
            assert line in notes(s)
        # No planted line is also a printed label.
        assert not set(s.unmappable) & set(s.expected)


def test_fictitious_names_only() -> None:
    for s in generate():
        for block in s.blocks:
            for item in block.items:
                for name in FORBIDDEN_NAMES:
                    assert name.casefold() not in item.value.casefold(), (s.id, name)


def test_render_every_delivery() -> None:
    samples = generate()
    by_delivery = {s.delivery: s for s in samples}
    pdf, mime = render(by_delivery["pdf"])
    assert mime == "application/pdf"
    assert pdf.startswith(b"%PDF")
    assert render(by_delivery["pdf"]) == (pdf, mime)
    assert len(pdf_pages(pdf)) == 1
    png, mime = render(by_delivery["scan"])
    assert mime == "image/png"
    assert png.startswith(b"\x89PNG")
    xlsx_sample = next(s for s in samples if s.delivery == "xlsx" and s.bilingual)
    data, _ = render(xlsx_sample)
    text = "\n".join(b.text for b in xlsx_blocks(data))
    for label in xlsx_sample.expected:
        assert label.split("@", 1)[0] in text
    for line in notes(xlsx_sample):
        assert line in text
    docx_sample = by_delivery["docx"]
    data, _ = render(docx_sample)
    text = "\n".join(b.text for b in docx_blocks(data))
    for label in docx_sample.expected:
        assert label.split("@", 1)[0] in text


def test_every_pdf_is_one_page() -> None:
    for s in generate():
        if s.delivery == "pdf":
            assert len(pdf_pages(render(s)[0], dpi=20)) == 1, s.id
