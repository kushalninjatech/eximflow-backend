"""The generic completeness check over government file inputs (ADR 0396): dotted paths, list
items, absent blocks, cancelled records and a kind's own cross-field check. Synthetic data."""

from __future__ import annotations

import dataclasses
import uuid
from datetime import date
from decimal import Decimal

from app.packs.gov_files import (
    GovFileAddress,
    GovFileInput,
    GovFileInputProblem,
    GovFileLine,
    GovFileParty,
    GovFileRecordType,
    GovFileTaxId,
)
from app.services.gov_files.inputs import (
    LINES_NOT_RECONCILED,
    Assembled,
    missing_fields,
    problems_for,
    reconcile,
)
from tests.packs.test_gov_file_kinds import export_kind

CANCELLED = "Cancelled invoices can't be filed."


def line(position: int, hs_code: str | None = "29141100") -> GovFileLine:
    return GovFileLine(
        position=position,
        description="Acetone (synthetic)",
        hs_code=hs_code,
        quantity=Decimal("1000"),
        unit="KGM",
        unit_value=Decimal("12.4500"),
        amount=Decimal("12450.0000"),
        currency="USD",
    )


def make(**kw: object) -> GovFileInput:
    values: dict[str, object] = {
        "record_id": uuid.uuid4(),
        "record_type": GovFileRecordType.INVOICE,
        "ref": "EXP-INV-0098",
        "issue_date": date(2026, 12, 1),
        "currency": "USD",
        "total_amount": Decimal("12450.0000"),
        "trade_direction": "export",
        "tax_treatment_code": None,
        "buyer_reference": None,
        "seller": GovFileParty(name="Synthetic Exports Pvt Ltd", country="IN"),
        "buyer": GovFileParty(
            name="Rhein Chemie Synthetic GmbH",
            country="DE",
            address=GovFileAddress(line1="Industriestr. 1", city="Köln", country="DE"),
            tax_ids=(GovFileTaxId(type="VAT", value="DE123456789"),),
        ),
        "lines": (line(1), line(2)),
        "declaration": None,
        "transport": None,
        "entity_country": "IN",
        **kw,
    }
    return GovFileInput(**values)  # type: ignore[arg-type]


def test_complete_input_misses_nothing() -> None:
    paths = ("ref", "buyer.address.line1", "lines[].hs_code", "buyer.tax_ids[].value", "lines")
    assert missing_fields(make(), paths) == ()


def test_scalar_and_blank_values() -> None:
    assert missing_fields(make(ref=None), ("ref",)) == ("ref",)
    assert missing_fields(make(ref="  "), ("ref",)) == ("ref",)
    # Zero is a value, not a missing one.
    assert missing_fields(make(total_amount=Decimal(0)), ("total_amount",)) == ()


def test_nested_and_absent_blocks() -> None:
    no_address = make(buyer=GovFileParty(name="Synthetic Buyer", country="DE"))
    assert missing_fields(no_address, ("buyer.address.line1", "buyer.name")) == (
        "buyer.address.line1",
    )
    assert missing_fields(make(buyer=None), ("buyer.address.line1",)) == ("buyer.address.line1",)
    assert missing_fields(make(), ("declaration.number", "transport.mode")) == (
        "declaration.number",
        "transport.mode",
    )


def test_list_items() -> None:
    one_without = make(lines=(line(1), line(2, hs_code=None)))
    assert missing_fields(one_without, ("lines[].hs_code",)) == ("lines[].hs_code",)
    assert missing_fields(make(lines=()), ("lines[].hs_code", "lines")) == ("lines",)
    no_ids = make(buyer=dataclasses.replace(make().buyer, tax_ids=()))  # type: ignore[type-var]
    assert missing_fields(no_ids, ("buyer.tax_ids[].value",)) == ("buyer.tax_ids",)


def test_problems_in_record_order_with_ref_always_required() -> None:
    kind = export_kind(required_fields=("buyer.address.line1", "lines[].hs_code"))
    good = make()
    draft = make(ref=None)
    no_hs = make(lines=(line(1, hs_code=""),))
    cancelled = make()
    records = [
        Assembled(no_hs, False),
        Assembled(good, False),
        Assembled(draft, False),
        Assembled(cancelled, True),
    ]
    problems = problems_for(records, kind, CANCELLED)
    assert problems == [
        GovFileInputProblem(record_id=no_hs.record_id, missing=("lines[].hs_code",)),
        GovFileInputProblem(record_id=draft.record_id, missing=("ref",)),
        GovFileInputProblem(record_id=cancelled.record_id, missing=(), message=CANCELLED),
    ]


def test_kind_check_runs_on_complete_records_only() -> None:
    seen: list[tuple[uuid.UUID, ...]] = []

    def check(inputs: tuple[GovFileInput, ...]) -> tuple[GovFileInputProblem, ...]:
        seen.append(tuple(i.record_id for i in inputs))
        return tuple(
            GovFileInputProblem(record_id=i.record_id, message="Buyer must be abroad.")
            for i in inputs
            if i.buyer is not None and i.buyer.country == "IN"
        )

    kind = export_kind(required_fields=(), check=check)
    domestic = make(buyer=GovFileParty(name="Synthetic Desi", country="IN"))
    abroad = make()
    draft = make(ref=None)
    problems = problems_for(
        [Assembled(abroad, False), Assembled(draft, False), Assembled(domestic, False)],
        kind,
        CANCELLED,
    )
    assert seen == [(abroad.record_id, domestic.record_id)]
    assert [(p.record_id, p.missing, p.message) for p in problems] == [
        (draft.record_id, ("ref",), None),
        (domestic.record_id, (), "Buyer must be abroad."),
    ]


# ---------------------------------------------------------------- decision 11a: own lines only


def test_reconcile_lines_with_the_invoice() -> None:
    two = (line(1), line(2))  # 2 x 12450.0000 USD
    total = Decimal("24900.00")
    assert reconcile(two, currency="USD", total=total, shared=False) is None
    # Within one minor unit per line.
    assert reconcile(two, currency="USD", total=Decimal("24900.02"), shared=False) is None
    assert reconcile((), currency="USD", total=total, shared=True) is None
    shared = reconcile(two, currency="USD", total=total, shared=True)
    assert shared is not None
    assert "other invoices" in shared
    eur = reconcile(two, currency="EUR", total=total, shared=False)
    assert eur == "The lines are in USD but the invoice is in EUR."
    source = reconcile(two, currency="USD", total=total, shared=False, source_currency="EUR")
    assert source == "The lines are in EUR but the invoice is in USD."
    off = reconcile(two, currency="USD", total=Decimal("24900.03"), shared=False)
    assert off == "The lines add up to 24900.0000 but the invoice total is 24900.03."
    no_value = (line(1), dataclasses.replace(line(2), amount=None))
    assert reconcile(no_value, currency="USD", total=total, shared=False) == (
        "Some lines have no value, so they can't be checked against the total."
    )
    yen = (dataclasses.replace(line(1), currency="JPY", amount=Decimal("1000")),)
    assert reconcile(yen, currency="JPY", total=Decimal("1001"), shared=False) is None
    assert reconcile(yen, currency="JPY", total=Decimal("1002"), shared=False) is not None


def test_unreconciled_lines_are_a_coded_problem() -> None:
    kind = export_kind(required_fields=())
    mine = make()
    problems = problems_for([Assembled(mine, False, "The lines don't add up.")], kind, CANCELLED)
    assert problems == [
        GovFileInputProblem(
            record_id=mine.record_id,
            message="The lines don't add up.",
            code=LINES_NOT_RECONCILED,
        )
    ]
