"""Synthetic broker checklist and shipping bill (ticket #701, AC5): India-origin only,
deterministic, truth keys are the reading contract, quotes are on the rendered page."""

from __future__ import annotations

import random

import pytest

from app.clients.rendering.base import RenderLimits
from app.clients.rendering.pdfium import PdfiumRenderer
from app.core.evidence import find_evidence
from app.packs.in_.tax_ids import validate_gstin, validate_iec
from evals.synth.documents import build, document_set
from evals.synth.generate import generate_shipment
from evals.synth.master import make_master
from evals.synth.render import render_pdf

KINDS = ("CUSTOMS_CHECKLIST", "EXPORT_DECL")
EXPECTED = frozenset(
    [
        "customs.declaration_number",
        "customs.declaration_date",
        "customs.office",
        "invoice.number",
        "invoice.date",
        "invoice.currency",
        "invoice.amount",
        "incoterm",
        "customs.value",
        "customs.value_local",
        "customs.exchange_rate",
        "shipper.name",
        "shipper.customs_id",
        "shipper.tax_id",
        "shipper.bank_code",
        "buyer.name",
        "consignee.text",
        "transport.pol",
        "transport.pod",
        "goods.destination_country",
        "goods.hs_code",
        "goods.packages_count",
        "goods.net_weight_kg",
        "goods.gross_weight_kg",
        "goods.marks",
        "customs.export_tax_basis",
        "customs.export_tax_amount",
        "customs.duty_remission_claimed",
        "customs.exporter_declaration",
        "line.description",
        "line.hs_code",
        "line.quantity",
        "line.amount",
        "line.scheme_code",
        "line.duty_remission_amount",
        "line.drawback_amount",
        "line.drawback_serial_no",
    ]
)
LIMITS = RenderLimits(dpi=72, max_px=1500, max_pages=10)
SEEDS = range(40)


def _masters() -> list:
    return [make_master(s) for s in SEEDS]


def test_in_only() -> None:
    masters = _masters()
    assert any(m.pol.country == "IN" for m in masters)
    assert any(m.pol.country != "IN" for m in masters)
    for m in masters:
        kinds = document_set(m)
        for k in KINDS:
            assert (k in kinds) is (m.pol.country == "IN")
        assert (m.customs is not None) is (m.pol.country == "IN")


def test_deterministic() -> None:
    for seed in (s for s in SEEDS if make_master(s).pol.country == "IN"):
        a, b = make_master(seed), make_master(seed)
        assert a.customs == b.customs
        for kind in KINDS:
            da, db = build(a, kind, random.Random(seed)), build(b, kind, random.Random(seed))
            assert da.truth() == db.truth()
            assert da.text_lines() == db.text_lines()


def test_titles_and_numbers() -> None:
    m = next(m for m in _masters() if m.pol.country == "IN")
    checklist = build(m, "CUSTOMS_CHECKLIST", random.Random(1))
    bill = build(m, "EXPORT_DECL", random.Random(1))
    assert checklist.title == "CHECKLIST FOR SHIPPING BILL"
    assert bill.title == "SHIPPING BILL FOR EXPORT"
    assert checklist.value_of("customs.declaration_number") is None
    assert checklist.value_of("customs.declaration_date") is None
    assert bill.value_of("customs.declaration_number") == m.customs.shipping_bill_number  # type: ignore[union-attr]
    assert bill.value_of("customs.office") is not None
    assert {t.value for t in bill.truth() if t.key == "line.scheme_code"} <= {"19", "60"}


def test_truth_keys_expected() -> None:
    seen: set[str] = set()
    for m in _masters():
        if m.pol.country != "IN":
            continue
        for kind in KINDS:
            keys = {t.key for t in build(m, kind, random.Random(m.seed)).truth()}
            assert keys <= EXPECTED, keys - EXPECTED
            seen |= keys
    # Every key the master can supply is printed somewhere.
    assert seen >= EXPECTED - {"goods.marks"}


def test_ids_valid() -> None:
    n = 0
    for m in _masters():
        c = m.customs
        if c is None:
            continue
        n += 1
        assert validate_gstin(c.gstin).ok, c.gstin
        assert validate_iec(c.iec).ok, c.iec
        assert c.gstin[2:12] == c.iec
        assert len(c.ad_code) == 14
        assert c.ad_code.isdigit()
        assert 2 <= -c.exchange_rate.as_tuple().exponent <= 4  # type: ignore[operator]
        assert len(c.claims) == len(m.lines)
    assert n


async def _words(pdf: bytes) -> list[list[object]]:
    return [
        list(p.words) async for p in PdfiumRenderer().render_pages(pdf, "application/pdf", LIMITS)
    ]


@pytest.mark.parametrize("kind", KINDS)
async def test_quotes_in_text(kind: str) -> None:
    seeds = [s for s in SEEDS if make_master(s).pol.country == "IN"][:3]
    assert seeds
    for seed in seeds:
        s = generate_shipment(seed, degrade_share=0)
        doc = s.files[kind].doc
        pdf = render_pdf(s.files[kind].doc, layout="plain", font="Helvetica")
        pages = await _words(pdf)
        for t in doc.truth():
            assert t.value in t.quote
            assert any(find_evidence(t.quote, words) for words in pages), (kind, t.key, t.quote)  # type: ignore[arg-type]


def test_claims_are_small_shares_and_scheme_60_has_no_drawback() -> None:
    seen = set()
    for m in _masters():
        c = m.customs
        if c is None:
            continue
        for ln, claim in zip(m.lines, c.claims, strict=True):
            inr = ln.amount * c.exchange_rate
            assert 0 < claim.duty_remission_amount < inr
            assert claim.drawback_amount < inr
            seen.add(claim.scheme_code)
            if claim.scheme_code == "60":
                assert claim.drawback_amount == 0
                assert claim.drawback_serial_no == ""
        keys = [t.key for t in build(m, "EXPORT_DECL", random.Random(1)).truth()]
        n60 = sum(1 for claim in c.claims if claim.scheme_code == "60")
        assert keys.count("line.drawback_amount") == len(c.claims) - n60
        assert keys.count("line.drawback_serial_no") == len(c.claims) - n60
    assert seen == {"19", "60"}
