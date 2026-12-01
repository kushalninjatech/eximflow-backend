"""Pure helpers of the LC service: amendment diffs and the LC terms checks run against."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from app.core.rules_constants import ShipmentTerm
from app.models.letter_of_credit import LetterOfCredit
from app.rules.lc.mt700 import parse_mt707
from app.services.letter_of_credit_service import _typed, amendment_changes, terms_of


def lc(**kw: object) -> LetterOfCredit:
    values: dict[str, object] = {
        "tenant_id": uuid.uuid4(),
        "lc_number": "LC-1",
        "currency": "USD",
        "amount": Decimal("1000.0000"),
        "tolerance_plus_pct": Decimal("10.00"),
        "tolerance_minus_pct": Decimal("10.00"),
        "expiry_date": date(2027, 1, 15),
        "latest_shipment_date": date(2026, 12, 15),
        "transhipment": "allowed",
        "partial_shipments": None,
        "presentation_days": 21,
        "port_of_loading": "MUNDRA",
        "raw_text": ":20:LC-1",
    }
    values.update(kw)
    return LetterOfCredit(**values)


def test_terms_of_maps_the_row() -> None:
    terms = terms_of(lc())
    assert terms.maximum_amount == Decimal("1100")
    assert terms.transhipment is ShipmentTerm.ALLOWED
    assert terms.partial_shipments is None


def test_amendment_changes_only_lists_real_changes() -> None:
    parsed = parse_mt707(
        ":20:LC-1\n:32B:USD500,\n:33B:USD100,\n:44C:261215\n:44E:MUNDRA\n:43T:NOT ALLOWED\n:39A:10/5"
    )
    changes = amendment_changes(lc(), parsed)
    assert changes == {
        "amount": {"from": "1000.0000", "to": "1400.0000"},
        "tolerance_minus_pct": {"from": "10.00", "to": "5"},
        "transhipment": {"from": "allowed", "to": "not_allowed"},
        "transhipment_text": {"from": None, "to": "NOT ALLOWED"},
    }


def test_amendment_changing_currency_is_listed() -> None:
    changes = amendment_changes(lc(), parse_mt707(":20:X\n:32B:EUR0,"))
    assert changes == {"currency": {"from": "USD", "to": "EUR"}}


def test_typed_round_trip() -> None:
    assert _typed("expiry_date", "2027-02-01") == date(2027, 2, 1)
    assert _typed("amount", "12.5") == Decimal("12.5")
    assert _typed("transhipment", "not_allowed") == "not_allowed"
    assert _typed("presentation_days", 15) == 15
    assert _typed("port_of_loading", None) is None
