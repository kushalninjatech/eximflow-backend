"""Pure service helpers: party tax ids, bank values, registration status and reminders."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.core.access_constants import RegistrationStatus
from app.core.exceptions import UnprocessableError
from app.services.bank_account_service import (
    audit_view,
    is_payable,
    masked_values,
    normalise_bank_values,
    recently_changed,
)
from app.services.company_service import registration_status, reminder_due, reminder_key
from app.services.party_service import validate_tax_ids
from tests.access_support import DE_BIC, DE_IBAN, DE_VAT, GSTIN, IN_IFSC, IN_SWIFT

# ---------------------------------------------------------------- party tax ids


def test_tax_ids_are_typed_and_normalised_by_the_party_country() -> None:
    assert validate_tax_ids("IN", [{"type": "gstin", "value": GSTIN.lower()}]) == [
        {"type": "GSTIN", "value": GSTIN, "status": "verified"}
    ]
    assert validate_tax_ids("DE", [{"type": "VAT", "value": "DE 987 654 328"}]) == [
        {"type": "VAT", "value": DE_VAT, "status": "verified"}
    ]
    assert validate_tax_ids("US", [{"type": "EIN", "value": "12-3456789"}]) == [
        {"type": "EIN", "value": "123456789", "status": "format_checked"}
    ]


def test_untyped_and_unknown_jurisdictions_keep_the_value() -> None:
    assert validate_tax_ids("IN", [{"type": "TAX", "value": "ab-12 34"}]) == [
        {"type": "TAX", "value": "AB1234", "status": "unverified"}
    ]
    assert validate_tax_ids("ZZ", [{"type": "NIF", "value": "x 1"}]) == [
        {"type": "NIF", "value": "X1", "status": "unverified"}
    ]


@pytest.mark.parametrize(
    ("country", "entry", "code"),
    [
        ("IN", {"type": "VAT", "value": DE_VAT}, "tax_id_type_unknown"),
        ("IN", {"type": "GSTIN", "value": "27AAPFU0939F1ZX"}, "tax_id_invalid"),
        ("DE", {"type": "VAT", "value": "DE987654321"}, "tax_id_invalid"),
    ],
)
def test_invalid_tax_ids_are_422(country: str, entry: dict[str, str], code: str) -> None:
    with pytest.raises(UnprocessableError) as err:
        validate_tax_ids(country, [entry])
    assert err.value.details is not None
    assert err.value.details["code"] == code
    assert err.value.field_errors is not None
    assert len(err.value.field_errors) == 1
    field = "type" if code == "tax_id_type_unknown" else "value"
    assert err.value.field_errors[0]["loc"] == ["body", "tax_ids", 0, field]


def test_every_refused_tax_id_is_a_field_error() -> None:
    entries = [
        {"type": "GSTIN", "value": GSTIN},
        {"type": "GSTIN", "value": "27AAPFU0939F1ZX"},
        {"type": "TAX", "value": "anything"},
        {"type": "VAT", "value": DE_VAT},
    ]
    with pytest.raises(UnprocessableError) as err:
        validate_tax_ids("IN", entries)
    exc = err.value
    assert exc.message == "2 tax ids need attention."
    assert exc.details is not None
    assert exc.details["code"] == "tax_id_invalid"  # the first refused id
    assert exc.details["validation"] == "tax_id.checksum"
    assert exc.field_errors == [
        {
            "loc": ["body", "tax_ids", 1, "value"],
            "msg": "GSTIN: This GSTIN has a wrong check character; please re-check the number.",
            "type": "tax_id.checksum",
        },
        {
            "loc": ["body", "tax_ids", 3, "type"],
            "msg": "VAT is not a tax id used in India. Use one of: GSTIN, IEC, PAN, OTHER, TAX.",
            "type": "tax_id.type_unknown",
        },
    ]


def test_unofficial_check_digit_mismatch_is_kept_with_format_status() -> None:
    # Canadian BN: Luhn is widely used but unpublished (ADR 0011): never a block.
    out = validate_tax_ids("CA", [{"type": "BN", "value": "123456789"}])
    assert out == [{"type": "BN", "value": "123456789", "status": "format_checked"}]


# ---------------------------------------------------------------- bank values


def test_bank_values_are_normalised() -> None:
    out = normalise_bank_values(
        {
            "iban": "de89 3704 0044 0532 0130 00",
            "swift_bic": "cobadeffxxx",
            "account_number": "1234-5678 90",
            "routing_code": "hdfc0000123",
            "routing_type": "IFSC",
            "ad_code": "0123456 7890123",
        },
        country="DE",
    )
    assert out["iban"] == DE_IBAN
    assert out["swift_bic"] == DE_BIC
    assert out["account_number"] == "1234567890"
    assert out["routing_code"] == IN_IFSC
    assert out["ad_code"] == "01234567890123"


@pytest.mark.parametrize(
    ("values", "country", "field"),
    [
        ({"iban": "DE00370400440532013000"}, "DE", "iban"),
        ({"swift_bic": IN_SWIFT}, "DE", "swift_bic"),  # Indian bank for a German account
        ({"swift_bic": "XX"}, "DE", "swift_bic"),
        ({"account_number": "12"}, "IN", "account_number"),
        ({"routing_code": "HDFC123", "routing_type": "IFSC"}, "IN", "routing_code"),
    ],
)
def test_bad_bank_values_are_422(values: dict[str, str], country: str, field: str) -> None:
    with pytest.raises(UnprocessableError) as err:
        normalise_bank_values(values, country=country)
    assert err.value.details == {"code": "bank_invalid", "field": field}


def test_masking_and_audit_view() -> None:
    row = SimpleNamespace(
        account_number="123456789012",
        iban=DE_IBAN,
        swift_bic=DE_BIC,
        routing_code=None,
        intermediary_swift=None,
        ad_code="01234567890123",
    )
    shown = masked_values(row, reveal=False)
    assert shown["account_number"] == "••••9012"
    assert shown["iban"] == "••••3000"
    assert masked_values(row, reveal=True)["iban"] == DE_IBAN
    assert audit_view({"iban": DE_IBAN, "label": "Main"}) == {"iban": "••••3000", "label": "Main"}


def test_payable_needs_verification_and_the_cooling_period() -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    cooling = timedelta(hours=72)
    row = SimpleNamespace(
        archived_at=None,
        verification_status="verified",
        details_changed_at=now - timedelta(hours=80),
    )
    assert is_payable(row, cooling, now)  # type: ignore[arg-type]
    row.details_changed_at = now - timedelta(hours=10)
    assert recently_changed(row.details_changed_at, cooling, now)
    assert not is_payable(row, cooling, now)  # type: ignore[arg-type]
    row.details_changed_at = now - timedelta(days=10)
    row.verification_status = "unverified"
    assert not is_payable(row, cooling, now)  # type: ignore[arg-type]


# ---------------------------------------------------------------- registrations


@pytest.mark.parametrize(
    ("valid_from", "valid_to", "status", "days"),
    [
        (None, None, RegistrationStatus.ACTIVE, None),
        (None, date(2027, 6, 1), RegistrationStatus.ACTIVE, 182),
        (None, date(2026, 12, 31), RegistrationStatus.EXPIRING, 30),
        (None, date(2026, 12, 1), RegistrationStatus.EXPIRING, 0),
        (None, date(2026, 11, 30), RegistrationStatus.EXPIRED, -1),
        (date(2027, 1, 1), date(2028, 1, 1), RegistrationStatus.NOT_YET_VALID, 396),
    ],
)
def test_registration_status(
    valid_from: date | None, valid_to: date | None, status: RegistrationStatus, days: int | None
) -> None:
    assert registration_status(valid_from, valid_to, date(2026, 12, 1)) == (status, days)


def test_reminders_fire_at_nine_local_time() -> None:
    due = reminder_due(date(2027, 3, 31), 30, ZoneInfo("Asia/Kolkata"))
    assert due == datetime(2027, 3, 1, 3, 30, tzinfo=UTC)
    rid = uuid.UUID(int=1)
    assert reminder_key(rid, date(2027, 3, 31), 7).endswith(":2027-03-31:7")
