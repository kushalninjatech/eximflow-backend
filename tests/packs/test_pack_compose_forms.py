"""Pack documents registry and India's EVD data (#679, ADR 0710). Hermetic."""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest

from app.packs import compose_forms as cf
from app.packs.compose_forms import (
    FORM_VALUE_KEYS,
    FormRow,
    PackDocument,
    offered_countries,
    pack_document,
    pack_only_types,
    register_pack_documents,
)

SOURCE = "A synthetic source (https://example.gov/form.pdf, read 2026-12-10)"


@pytest.fixture
def restored() -> Iterator[None]:
    saved = cf._snapshot_for_tests()
    try:
        yield
    finally:
        cf._restore_for_tests(saved)


def _doc(**kw: object) -> PackDocument:
    fields: dict[str, object] = {
        "doc_type": "TEST_FORM",
        "title": "TEST FORM",
        "rows": (FormRow(key="invoice.number", label="Invoice"), FormRow(key=None, label="Blank")),
        "declaration": "I declare.",
        "sources": (SOURCE,),
        "verify": "everything",
    }
    fields.update(kw)
    return PackDocument(**fields)  # type: ignore[arg-type]


def test_registry_by_country(restored: None) -> None:
    doc = _doc()
    register_pack_documents("MX", (doc,))
    register_pack_documents("MX", (doc,))  # the same object again: a no-op
    assert pack_document("MX", "TEST_FORM") is doc
    assert pack_document("mx", "TEST_FORM") is doc
    for other in ("DE", "AE", "US", "IN", None, ""):
        assert pack_document(other, "TEST_FORM") is None
    assert pack_document("MX", "TEST_FORM", purpose="other") is None
    assert "TEST_FORM" in pack_only_types()
    assert offered_countries("TEST_FORM") == ("MX",)
    assert offered_countries("CI") is None
    with pytest.raises(ValueError, match="already registered"):
        register_pack_documents("MX", (_doc(),))


def test_unknown_row_key_or_no_source_is_refused() -> None:
    with pytest.raises(ValueError, match="not a known form value"):
        FormRow(key="invoice.colour", label="Colour")
    with pytest.raises(ValueError, match="at least one source"):
        _doc(sources=())
    with pytest.raises(ValueError, match="read YYYY-MM-DD"):
        _doc(sources=("A source without a link",))
    with pytest.raises(ValueError, match="read YYYY-MM-DD"):
        _doc(sources=("Plain http (http://example.gov/x, read 2026-12-10)",))
    with pytest.raises(ValueError, match="1-60 rows"):
        _doc(rows=())
    with pytest.raises(ValueError, match="title"):
        _doc(title=" ")
    with pytest.raises(ValueError, match="label"):
        FormRow(key=None, label="x" * 301)


def test_india_evd_is_sourced_and_unverified() -> None:
    evd = pack_document("IN", "EVD")
    assert evd is not None
    assert "EVD" in pack_only_types()
    assert offered_countries("EVD") == ("IN",)
    assert len(evd.rows) >= 1
    assert all(row.key is None or row.key in FORM_VALUE_KEYS for row in evd.rows)
    assert evd.declaration
    assert evd.verified is False
    assert evd.verify
    assert evd.sources
    for source in evd.sources:
        assert re.search(r"\(https://\S+, read \d{4}-\d{2}-\d{2}\)$", source)
    # The rows master data fills, by key (labels are the pack's words).
    keys = {row.key for row in evd.rows}
    assert {"shipping_bill.number_and_date", "invoice.number_and_date", "payment_terms"} <= keys
    for country in ("DE", "AE", "US"):
        assert pack_document(country, "EVD") is None
