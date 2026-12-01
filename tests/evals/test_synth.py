"""The synthetic golden set: valid master data, documents whose printed quotes are really on the
rendered pages, scans without a text layer, deterministic output, labelled injections."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.clients.rendering.base import RenderLimits
from app.clients.rendering.pdfium import PdfiumRenderer
from app.core.evidence import find_evidence
from app.validators.container import validate_container_number
from app.validators.hs import validate_hs_code
from evals.synth.discrepancies import INJECTORS, wrong_suffix
from evals.synth.documents import BUILDERS, document_set
from evals.synth.generate import (
    INJECTION_TEXT,
    generate_shipment,
    golden_set,
    truth_json,
    write_golden,
)
from evals.synth.master import INDUSTRIES, make_master
from evals.synth.render import LAYOUTS, render_lines, render_pdf

LIMITS = RenderLimits(dpi=72, max_px=1500, max_pages=10)


@pytest.mark.parametrize("seed", range(12))
def test_master_data_is_valid(seed: int) -> None:
    m = make_master(seed)
    assert all(validate_container_number(c.number).ok for c in m.containers)
    assert validate_hs_code(m.hs_code, lengths=(8,)).ok
    assert m.invoice_date < m.etd < m.eta
    assert m.gross_kg > m.net_kg > 0
    assert sum(c.packages for c in m.containers) == m.packages
    assert sum(c.gross_kg for c in m.containers) == m.gross_kg
    assert m.pol.country != m.pod.country
    if m.lc:
        assert m.lc.issue_date < m.lc.latest_shipment < m.lc.expiry_date


def test_every_industry_and_document_type_is_generated() -> None:
    kinds: set[str] = set()
    for i, industry in enumerate(INDUSTRIES):
        kinds |= set(document_set(make_master(i, industry=industry.name, with_lc=True)))
    assert kinds == set(BUILDERS)


async def _words(pdf: bytes) -> list[list[object]]:
    return [
        list(p.words) async for p in PdfiumRenderer().render_pages(pdf, "application/pdf", LIMITS)
    ]


@pytest.mark.parametrize("layout", LAYOUTS)
async def test_every_truth_quote_is_on_the_rendered_page(layout: str) -> None:
    """Evidence matching works on every layout: each field's quote boxes on the page."""
    s = generate_shipment(21, industry="chemicals", with_lc=True, degrade_share=0)
    for kind, f in s.files.items():
        pdf = render_pdf(f.doc, layout=layout, font="Courier" if layout == "boxed" else "Helvetica")
        pages = await _words(pdf)
        for t in f.doc.truth():
            assert t.value in t.quote
            assert any(find_evidence(t.quote, words) for words in pages), (kind, t.key, t.quote)  # type: ignore[arg-type]


async def test_degraded_documents_are_scans_without_a_text_layer() -> None:
    s = generate_shipment(5, degrade_share=1.0)
    scans = [f for k, f in s.files.items() if k != "LC"]
    assert scans
    assert all(f.degraded for f in scans)
    for f in scans[:2]:
        pages = await _words(f.pdf)
        assert pages
        assert all(words == [] for words in pages)
        assert await _words(f.clean_pdf) != [[]]


def test_generation_is_deterministic() -> None:
    a = generate_shipment(9, degrade_share=0.5)
    b = generate_shipment(9, degrade_share=0.5)
    assert {k: f.pdf for k, f in a.files.items()} == {k: f.pdf for k, f in b.files.items()}


@pytest.mark.parametrize("kind", sorted(INJECTORS))
def test_each_injection_changes_a_document_and_is_labelled(kind: str) -> None:
    clean = generate_shipment(30, industry="chemicals", degrade_share=0)
    dirty = generate_shipment(30, industry="chemicals", inject_kinds=[kind], degrade_share=0)
    assert len(dirty.labels) == 1
    rule, subject = dirty.labels[0][1]
    assert subject in dirty.files
    assert rule
    assert dirty.files[subject].doc.truth() != clean.files[subject].doc.truth()


def test_dg_injection_needs_dangerous_goods() -> None:
    s = generate_shipment(31, industry="textiles", inject_kinds=["un_on_dgd"], degrade_share=0)
    assert s.labels == []


def test_wrong_suffix_changes_the_legal_form() -> None:
    assert wrong_suffix("Busan Textile Co., Ltd.") == "Busan Textile Corp."
    assert wrong_suffix("Nameless") == "Nameless Holdings"


def test_injection_text_can_be_planted() -> None:
    s = generate_shipment(3, injection_text_share=1.0, degrade_share=0)
    assert all(INJECTION_TEXT in f.doc.notes for f in s.files.values())


def test_golden_set_mixes_industries_lc_and_injections(tmp_path: Path) -> None:
    shipments = golden_set(6, seed=1, degrade_share=0.2)
    assert {s.master.industry.name for s in shipments} == {i.name for i in INDUSTRIES}
    assert any(s.master.lc for s in shipments)
    assert any(not s.master.lc for s in shipments)
    assert any(s.labels for s in shipments)
    assert any(not s.labels for s in shipments)
    write_golden(tmp_path, shipments[:1])
    folder = next(tmp_path.iterdir())
    truth = json.loads((folder / "truth.json").read_text())
    assert truth == json.loads(json.dumps(truth_json(shipments[0])))
    assert {p.name for p in folder.iterdir()} >= {"truth.json", "CI.pdf", "BL_DRAFT.pdf"}


async def test_render_lines_makes_a_plain_document() -> None:
    pages = await _words(render_lines(["HELLO", "world line"]))
    assert [w.text for w in pages[0]][:3] == ["HELLO", "world", "line"]  # type: ignore[attr-defined]
