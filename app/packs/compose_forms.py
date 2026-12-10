"""Pack documents: documents only one country's exporters draft (ADR 0710, "Pack documents").

Some shipment documents exist in one jurisdiction only (India's export value declaration, the
letter of authority to a customs broker...). Their title, the form's rows in order, the
declaration and the sources are jurisdiction data (hard rule 9), so the core never holds them: a
country pack registers a `PackDocument` for its pack code (`register_pack_documents("IN", ...)`),
and compose offers the document type only to a company in that pack's country.

A row names one key of `FORM_VALUE_KEYS` (the values compose can fill from master data) or `None`
(a blank row the person fills in the document's data editor). The core resolves each key; a pack
can't name a key the core does not know (registration fails). `CountryPack` itself gets no field,
as for certificate-of-origin forms (ADR 0359).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

# Values compose fills from master data; a pack row names one of them (or none: a blank row).
FORM_VALUE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "exporter.name_address",
        "exporter.iec",
        "exporter.gstin",
        "exporter.pan",
        "buyer.name_address",
        "consignee.name_address",
        "invoice.number",
        "invoice.date",
        "invoice.currency",
        "invoice.total",
        "shipping_bill.number",
        "shipping_bill.date",
        "shipping_bill.port",
        "incoterm",
        "payment_terms",
        "pol",
        "pod",
        "destination_country",
        "goods.description",
        "goods.hs_codes",
        "shipment.ref",
        # A form row that asks for a number and its date together ("Invoice No. & Date").
        "invoice.number_and_date",
        "shipping_bill.number_and_date",
    }
)
# #680 appends its keys in its own block below (FORM_VALUE_KEYS = FORM_VALUE_KEYS | {...}).

_SOURCE = re.compile(r"^\S.* \(https://\S+, read \d{4}-\d{2}-\d{2}\)$")


@dataclass(frozen=True, slots=True, kw_only=True)
class FormRow:
    """One row of the official form: `label` in the form's own words, `key` the master-data value
    compose prints in it (None: a blank the person fills)."""

    key: str | None
    label: str

    def __post_init__(self) -> None:
        if not self.label.strip() or len(self.label) > 300:
            raise ValueError("a form row has a label of 1-300 characters")
        if self.key is not None and self.key not in FORM_VALUE_KEYS:
            raise ValueError(f"form row key {self.key!r} is not a known form value")


@dataclass(frozen=True, slots=True, kw_only=True)
class PackDocument:
    """A document a pack registers: printed `title`, the form's `rows` in order, the
    `declaration` printed below them verbatim, `purpose` (a variant of the same type, #680),
    `sources` ("<title> (<https URL>, read YYYY-MM-DD)"), and `verify` (what to check) while
    `verified` is False (only a qualified person verifies, ADR 0250 §9)."""

    doc_type: str
    title: str
    rows: tuple[FormRow, ...]
    declaration: str | None = None
    purpose: str | None = None
    sources: tuple[str, ...]
    verify: str | None = None
    verified: bool = False

    def __post_init__(self) -> None:
        if not self.doc_type.strip():
            raise ValueError("a pack document names its document type")
        if not self.title.strip() or len(self.title) > 200:
            raise ValueError("a pack document has a title of 1-200 characters")
        if not 1 <= len(self.rows) <= 60:
            raise ValueError("a pack document has 1-60 rows")
        for row in self.rows:
            if not isinstance(row, FormRow):
                raise ValueError("pack document rows are FormRow")
            if row.key is not None and row.key not in FORM_VALUE_KEYS:
                raise ValueError(f"form row key {row.key!r} is not a known form value")
        if self.declaration is not None and not self.declaration.strip():
            raise ValueError("a pack document's declaration is None or text")
        if self.purpose is not None and not self.purpose.strip():
            raise ValueError("a pack document's purpose is None or text")
        if not self.sources:
            raise ValueError("a pack document cites at least one source")
        for source in self.sources:
            if not _SOURCE.match(source):
                raise ValueError(
                    f"source {source!r} must read '<title> (<https URL>, read YYYY-MM-DD)'"
                )


# (pack code, doc type, purpose) -> document
_DOCUMENTS: dict[tuple[str, str, str | None], PackDocument] = {}


def register_pack_documents(pack_code: str, docs: Sequence[PackDocument]) -> None:
    """Register `docs` for a pack code (`"IN"`). Registering the same object again is a no-op;
    another document for the same (pack, type, purpose) is a programming error."""
    for doc in docs:
        key = (pack_code, doc.doc_type, doc.purpose)
        existing = _DOCUMENTS.get(key)
        if existing is not None and existing is not doc:
            raise ValueError(
                f"pack document {doc.doc_type} ({doc.purpose}) already registered for {pack_code}"
            )
    for doc in docs:
        _DOCUMENTS[(pack_code, doc.doc_type, doc.purpose)] = doc


def _loaded() -> None:
    """Import every pack, so their registrations ran."""
    import app.packs.registry  # noqa: F401


def pack_document(
    country: str | None, doc_type: str, purpose: str | None = None
) -> PackDocument | None:
    """The document the pack of `country` registers for `doc_type` (and `purpose`), else None.
    Never falls back to another pack: a pack document is that pack's only."""
    from app.packs.registry import get_pack

    code = (country or "").strip().upper()
    if not code:
        return None
    _loaded()
    return _DOCUMENTS.get((get_pack(code).code, doc_type, purpose))


def pack_only_types() -> frozenset[str]:
    """Document types only offered where a pack registers them."""
    _loaded()
    return frozenset(doc_type for _, doc_type, _ in _DOCUMENTS)


def offered_countries(doc_type: str) -> tuple[str, ...] | None:
    """The pack codes that register `doc_type`, sorted; None when no pack does (every country).
    These are pack codes, not always countries: a regional pack would return its own code (e.g.
    "EU"), so a caller that needs countries expands a regional code itself."""
    _loaded()
    codes = sorted({pack for pack, t, _ in _DOCUMENTS if t == doc_type})
    return tuple(codes) or None


def _snapshot_for_tests() -> dict[tuple[str, str, str | None], PackDocument]:
    """The registrations as they are (tests restore them with `_restore_for_tests`)."""
    _loaded()
    return dict(_DOCUMENTS)


def _restore_for_tests(saved: dict[tuple[str, str, str | None], PackDocument]) -> None:
    _DOCUMENTS.clear()
    _DOCUMENTS.update(saved)


# --- #680 CB_AUTH and AD_LETTER: the broker and bank keys, and a type's purposes (ADR 0710).
FORM_VALUE_KEYS = FORM_VALUE_KEYS | {  # type: ignore[misc]
    "broker.name_address",
    "broker.licence",
    "bank.name_address",
    "bank.ad_code",
    "bank.account_number",
}


def offered_in(country: str | None, doc_type: str) -> bool:
    """Whether the pack of `country` registers `doc_type` (with any purpose or none)."""
    from app.packs.registry import get_pack

    code = (country or "").strip().upper()
    if not code:
        return False
    _loaded()
    pack = get_pack(code).code
    return any(p == pack and t == doc_type for p, t, _ in _DOCUMENTS)


def purposes(country: str | None, doc_type: str) -> tuple[str, ...]:
    """The purposes the pack of `country` registers for `doc_type`, in registration order; empty
    for a type registered without purposes (or not registered there)."""
    from app.packs.registry import get_pack

    code = (country or "").strip().upper()
    if not code:
        return ()
    _loaded()
    pack = get_pack(code).code
    return tuple(
        purpose
        for p, t, purpose in _DOCUMENTS
        if p == pack and t == doc_type and purpose is not None
    )


# --- end #680
