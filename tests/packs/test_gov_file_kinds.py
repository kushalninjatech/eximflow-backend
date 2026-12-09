"""Government file kinds (ADR 0396): declaration checks, the pack-fact key, EU member-state
narrowing and unique codes in every registered pack. Synthetic kinds only."""

from __future__ import annotations

import dataclasses
from datetime import date
from typing import Any

import pytest

from app.core.rules_constants import FactStatus
from app.packs.facts import to_verify, verified
from app.packs.gov_files import (
    GovFileDirection,
    GovFileFormat,
    GovFileInput,
    GovFileKind,
    GovFileRecordType,
    GovFileResponseRow,
    GovFileUpload,
    field_path_error,
)
from app.packs.registry import get_pack, list_packs

SOURCE = "https://example.test/synthetic-portal-spec"


def _build(inputs: tuple[GovFileInput, ...], on: date) -> bytes:
    return b"{}"


def _parse(upload: GovFileUpload) -> tuple[GovFileResponseRow, ...]:
    return ()


def export_kind(code: str = "SYN_EXPORT_JSON", **kw: Any) -> GovFileKind:
    values: dict[str, Any] = {
        "code": code,
        "name": "Synthetic upload file",
        "direction": GovFileDirection.EXPORT_FILE,
        "record_type": GovFileRecordType.INVOICE,
        "format": GovFileFormat.JSON,
        "schema_version": "1.0",
        "required_fields": ("ref", "buyer.address.line1", "lines[].hs_code"),
        "build": _build,
        "provenance": to_verify(SOURCE, what="the portal's schema"),
        **kw,
    }
    return GovFileKind(**values)


def response_kind(code: str = "SYN_RESPONSE_JSON", **kw: Any) -> GovFileKind:
    values: dict[str, Any] = {
        "code": code,
        "name": "Synthetic response file",
        "direction": GovFileDirection.IMPORT_RESPONSE,
        "record_type": GovFileRecordType.INVOICE,
        "format": GovFileFormat.JSON,
        "schema_version": "1.0",
        "parse": _parse,
        "e_invoice_scheme": "IRN",
        "provenance": verified(SOURCE),
        **kw,
    }
    return GovFileKind(**values)


def test_kind_validation() -> None:
    assert export_kind().status is FactStatus.TO_VERIFY
    assert response_kind().status is FactStatus.VERIFIED
    with pytest.raises(ValueError, match="export file kind"):
        export_kind(build=None)
    with pytest.raises(ValueError, match="export file kind"):
        export_kind(parse=_parse)
    with pytest.raises(ValueError, match="response kind parses"):
        response_kind(parse=None)
    with pytest.raises(ValueError, match="response kind parses"):
        response_kind(build=_build)
    with pytest.raises(ValueError, match="e-invoice scheme"):
        export_kind(e_invoice_scheme="IRN")
    with pytest.raises(ValueError, match="belong to export kinds"):
        response_kind(required_fields=("ref",))
    with pytest.raises(ValueError, match="UPPER_SNAKE"):
        export_kind("syn-export")
    with pytest.raises(ValueError, match="at most 48"):
        export_kind("S" * 49)
    with pytest.raises(ValueError, match="no field"):
        export_kind(required_fields=("buyer.fax",))
    with pytest.raises(ValueError, match="not a list"):
        export_kind(required_fields=("buyer[].name",))
    with pytest.raises(ValueError, match="listed once"):
        export_kind(required_fields=("ref", "ref"))
    with pytest.raises(ValueError, match="member_state"):
        export_kind(member_state="Italy")
    assert field_path_error("buyer.tax_ids[].value") is None
    assert field_path_error("lines[].hs_code") is None
    assert field_path_error("Lines.x") is not None


def test_keyed_and_narrowed() -> None:
    union = export_kind("SYN_EU_WIDE")
    italian = export_kind("SYN_IT_ONLY", member_state="IT")
    eu = dataclasses.replace(get_pack("EU"), gov_file_kinds=(union, italian))
    keyed = dict(eu.keyed_facts())
    assert keyed["gov_file:SYN_EU_WIDE"] is union
    assert keyed["gov_file:SYN_IT_ONLY:IT"] is italian
    # Kinds come last, so no other fact's key moves.
    assert list(keyed)[-2:] == ["gov_file:SYN_EU_WIDE", "gov_file:SYN_IT_ONLY:IT"]
    assert set(get_pack("EU").keyed_facts()) <= set(eu.keyed_facts())

    assert eu.narrowed_to("IT").gov_file_kinds == (union, italian)
    assert eu.narrowed_to("PL").gov_file_kinds == (union,)
    assert eu.narrowed_to("IT").gov_file_kind("syn_it_only") is italian
    assert eu.narrowed_to("PL").gov_file_kind("SYN_IT_ONLY") is None

    dated = export_kind("SYN_DATED", effective_from=date(2027, 1, 1))
    pack = dataclasses.replace(get_pack("IN"), gov_file_kinds=(dated,))
    assert pack.gov_file_kind("SYN_DATED") is dated
    assert pack.gov_file_kind("SYN_DATED", on=date(2026, 12, 31)) is None
    assert pack.gov_file_kind("SYN_DATED", on=date(2027, 1, 1)) is dated


def test_codes_unique_per_pack() -> None:
    for pack in list_packs():
        codes = [k.code for k in pack.gov_file_kinds]
        assert len(codes) == len(set(codes)), pack.code
        for kind in pack.gov_file_kinds:
            assert pack.gov_file_kind(kind.code) is not None
