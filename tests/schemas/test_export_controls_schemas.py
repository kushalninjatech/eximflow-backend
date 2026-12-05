"""Export-control schemas (ADR 0284, AC6): amounts and quantities are exact Decimal strings (never
JSON floats), countries ISO 3166-1 alpha-2, currencies ISO 4217, and the combinations a licence,
classification or statement can't have are refused before the service sees them."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.export_control_constants import ClassificationMethod, LicenceKind
from app.schemas.export_controls import (
    ClassificationCreate,
    ClassificationRead,
    DrawdownRead,
    EndUserStatementCreate,
    EndUserStatementRead,
    LicenceCreate,
    LicenceRead,
    LicenceUpdate,
)

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def licence(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "regime": "ear",
        "authority": "BIS",
        "number": "D1234567",
        "kind": "individual",
        "valid_from": "2026-01-01",
        "valid_to": "2027-12-31",
        "currency": "usd",
        "value_cap": "250000.00",
        "quantity_cap": "1200",
        "quantity_unit": "c62",
        "countries": ["de", "FR"],
        "end_users": [{"name": "Synthetic Networks GmbH", "country": "de"}],
        "items": [{"code": "5A002", "product_id": None}],
    }
    body.update(overrides)
    return body


def errors(exc: pytest.ExceptionInfo[ValidationError]) -> str:
    return " | ".join(f"{e['loc']}: {e['msg']}" for e in exc.value.errors())


# ---------------------------------------------------------------- licences


def test_licence_create_normalises_codes_and_keeps_amounts_exact() -> None:
    created = LicenceCreate.model_validate(licence())
    assert created.regime == "EAR"
    assert created.currency == "USD"
    assert created.quantity_unit == "C62"
    assert created.countries == ["DE", "FR"]
    assert created.end_users[0].country == "DE"
    assert created.value_cap == Decimal("250000.00")
    assert isinstance(created.quantity_cap, Decimal)
    assert created.kind is LicenceKind.INDIVIDUAL


@pytest.mark.parametrize("field", ["value_cap", "quantity_cap"])
def test_licence_caps_refuse_json_floats(field: str) -> None:
    with pytest.raises(ValidationError, match="Send this as a string"):
        LicenceCreate.model_validate(licence(**{field: 1200.5}))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("value_cap", "0"),
        ("value_cap", "-1"),
        ("value_cap", "1.23456"),
        ("value_cap", "12345678901234567.0"),
        ("quantity_cap", "0"),
        ("quantity_cap", "abc"),
    ],
)
def test_licence_caps_are_positive_numeric_18_4(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        LicenceCreate.model_validate(licence(**{field: value}))


@pytest.mark.parametrize(
    "countries",
    [["DEU"], ["D"], ["XX"], ["de", "DE"], ["1A"], [""]],
)
def test_licence_countries_are_known_iso_alpha_2_listed_once(countries: list[str]) -> None:
    with pytest.raises(ValidationError):
        LicenceCreate.model_validate(licence(countries=countries))


@pytest.mark.parametrize("currency", ["US", "USDX", "XXX", "ZZZ", "1US"])
def test_licence_currency_is_iso_4217(currency: str) -> None:
    with pytest.raises(ValidationError):
        LicenceCreate.model_validate(licence(currency=currency))


def test_end_user_country_is_iso_alpha_2() -> None:
    with pytest.raises(ValidationError):
        LicenceCreate.model_validate(licence(end_users=[{"name": "Synthetic", "country": "GER"}]))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"currency": None}, "A value cap needs its currency"),
        ({"quantity_unit": None}, "A quantity cap needs its unit"),
        ({"valid_from": "2027-01-01", "valid_to": "2026-12-31"}, "can't expire before it starts"),
        ({"kind": "general"}, "A general licence needs its name"),
        ({"items": [{}]}, "An item names a control code or a product"),
        ({"regime": "ear-99"}, "String should match pattern"),
        ({"number": "  "}, "at least 1 character"),
        ({"kind": "open"}, "Input should be"),
        ({"value_used": "10"}, "Extra inputs are not permitted"),
    ],
)
def test_licence_create_refuses_inconsistent_bodies(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError) as exc:
        LicenceCreate.model_validate(licence(**changes))
    assert message in errors(exc)


def test_a_general_licence_with_its_name_and_no_caps() -> None:
    general = LicenceCreate.model_validate(
        {
            "regime": "UK_SECL",
            "authority": "ECJU",
            "number": "OGEL-DU-2026",
            "kind": "general",
            "general_name": "OGEL Dual-Use Items",
        }
    )
    assert (general.value_cap, general.currency, general.countries) == (None, None, [])


def test_licence_update_checks_what_was_sent_together() -> None:
    assert LicenceUpdate.model_validate({}).model_fields_set == set()
    assert LicenceUpdate.model_validate({"value_cap": "10"}).value_cap == Decimal("10")
    with pytest.raises(ValidationError, match="A value cap needs its currency"):
        LicenceUpdate.model_validate({"value_cap": "10", "currency": None})
    with pytest.raises(ValidationError, match="A quantity cap needs its unit"):
        LicenceUpdate.model_validate({"quantity_cap": "10", "quantity_unit": None})
    with pytest.raises(ValidationError, match="can't expire before it starts"):
        LicenceUpdate.model_validate({"valid_from": "2027-01-02", "valid_to": "2027-01-01"})
    with pytest.raises(ValidationError, match="A general licence needs its name"):
        LicenceUpdate.model_validate({"kind": "general", "general_name": None})
    with pytest.raises(ValidationError, match="Send this as a string"):
        LicenceUpdate.model_validate({"quantity_cap": 1.5})
    with pytest.raises(ValidationError):
        LicenceUpdate.model_validate({"countries": ["USA"]})
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        LicenceUpdate.model_validate({"number": "D7654321"})


def test_licence_read_serialises_amounts_as_4_decimal_strings() -> None:
    row = SimpleNamespace(
        id=uuid.uuid4(),
        entity_id=uuid.uuid4(),
        regime="EAR",
        authority="BIS",
        number="D1234567",
        kind="individual",
        general_name=None,
        valid_from=date(2026, 1, 1),
        valid_to=None,
        currency="USD",
        value_cap=Decimal("250000"),
        quantity_cap=None,
        quantity_unit=None,
        value_used=Decimal("1250.5"),
        quantity_used=Decimal(0),
        countries=["DE"],
        end_users=[],
        items=[{"code": "5A002", "product_id": None}],
        document_id=None,
        archived_at=None,
        version=1,
        created_at=NOW,
        updated_at=NOW,
    )
    body = LicenceRead.model_validate(row).model_dump(mode="json")
    assert (body["value_cap"], body["value_used"], body["quantity_used"]) == (
        "250000.0000",
        "1250.5000",
        "0.0000",
    )
    assert body["quantity_cap"] is None
    assert body["kind"] == "individual"


def test_drawdown_read_serialises_amounts_as_strings() -> None:
    row = SimpleNamespace(
        id=uuid.uuid4(),
        licence_id=uuid.uuid4(),
        shipment_id=uuid.uuid4(),
        shipment_line_id=None,
        quantity=Decimal("12"),
        value=Decimal("4800.25"),
        currency="USD",
        created_at=NOW,
        created_by=None,
        reversed_at=None,
        source="clearance",
        reversed_by=None,
        reversal_reason=None,
        note=None,
    )
    body = DrawdownRead.model_validate(row).model_dump(mode="json")
    assert (body["quantity"], body["value"], body["currency"]) == ("12.0000", "4800.2500", "USD")


# ---------------------------------------------------------------- classifications


def classification(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "product_id": str(uuid.uuid4()),
        "regime": "ear",
        "code": " 5A002 ",
        "method": "supplier",
        "review_on": "2027-06-30",
    }
    body.update(overrides)
    return body


def test_classification_with_a_code() -> None:
    created = ClassificationCreate.model_validate(classification())
    assert (created.regime, created.code, created.not_listed) == ("EAR", "5A002", False)
    assert created.method is ClassificationMethod.SUPPLIER
    assert created.list_version is None  # the service fills the regime's version


def test_classification_not_listed_has_no_code() -> None:
    created = ClassificationCreate.model_validate(classification(code=None, not_listed=True))
    assert (created.code, created.not_listed) == (None, True)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"not_listed": True}, "not listed has no control code"),
        ({"code": None}, "Give the control code, or mark the product as not listed"),
        ({"code": "x" * 33}, "at most 32 characters"),
        ({"list_version": "v" * 121}, "at most 120 characters"),
        ({"method": "guess"}, "Input should be"),
        ({"regime": "R" * 25}, "at most 24"),
    ],
)
def test_classification_refuses_inconsistent_bodies(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError) as exc:
        ClassificationCreate.model_validate(classification(**changes))
    assert message in errors(exc)


def test_classification_read_from_a_row() -> None:
    row = SimpleNamespace(
        id=uuid.uuid4(),
        product_id=uuid.uuid4(),
        regime="EAR",
        code=None,
        not_listed=True,
        list_version="15 CFR 774 Supp. 1 (2026)",
        method="self",
        classified_by=uuid.uuid4(),
        evidence_document_id=None,
        review_on=None,
        notes=None,
        archived_at=None,
        version=2,
        created_at=NOW,
        updated_at=NOW,
    )
    read = ClassificationRead.model_validate(row)
    assert (read.not_listed, read.method, read.version) == (True, ClassificationMethod.SELF, 2)


# ---------------------------------------------------------------- end-user statements


def test_end_user_statement_dates() -> None:
    party, document = uuid.uuid4(), uuid.uuid4()
    ok = EndUserStatementCreate.model_validate(
        {"party_id": str(party), "document_id": str(document), "signed_on": "2026-11-01"}
    )
    assert (ok.licence_id, ok.party_id, ok.valid_to) == (None, party, None)
    with pytest.raises(ValidationError, match="can't expire before it was signed"):
        EndUserStatementCreate.model_validate(
            {
                "party_id": str(party),
                "document_id": str(document),
                "signed_on": "2026-11-01",
                "valid_to": "2026-10-31",
            }
        )
    with pytest.raises(ValidationError):
        EndUserStatementCreate.model_validate({"party_id": str(party)})
    read = EndUserStatementRead.model_validate(
        SimpleNamespace(
            id=uuid.uuid4(),
            licence_id=None,
            party_id=party,
            document_id=document,
            signed_on=date(2026, 11, 1),
            valid_to=None,
            archived_at=None,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    assert read.document_id == document
