"""Phone numbers (E.164) and email addresses."""

from __future__ import annotations

import phonenumbers
import pytest

from app.validators.codes import ValidationCode
from app.validators.contact import normalize_email, normalize_phone

REGIONS = ["IN", "AE", "DE", "FR", "US", "CA", "MX", "CN", "VN", "ID", "TH", "BD", "KR", "JP",
           "ZA", "KE", "NG", "EG", "MA", "GB", "NL", "SG"]  # fmt: skip


def _example(region: str) -> phonenumbers.PhoneNumber:
    n = phonenumbers.example_number_for_type(region, phonenumbers.PhoneNumberType.MOBILE)
    assert n is not None
    return n


@pytest.mark.parametrize("region", REGIONS)
def test_international_format_round_trips(region: str) -> None:
    n = _example(region)  # libphonenumber's reserved example numbers, not real subscribers
    e164 = phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)
    intl = phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.INTERNATIONAL)
    r = normalize_phone(intl)
    assert r.ok
    assert r.value is not None
    assert r.value.e164 == e164
    assert r.value.region == region
    assert normalize_phone(r.value.international).value == r.value


@pytest.mark.parametrize("region", REGIONS)
def test_national_format_needs_default_region(region: str) -> None:
    n = _example(region)
    national = phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.NATIONAL)
    r = normalize_phone(national, default_region=region.lower())
    assert r.ok
    assert r.value is not None
    assert r.value.e164 == phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)


def test_missing_country_code() -> None:
    assert normalize_phone("022 1234 5678").code is ValidationCode.PHONE_REGION_REQUIRED


@pytest.mark.parametrize(
    ("raw", "region", "code"),
    [
        ("", None, ValidationCode.REQUIRED),
        ("+91 12", None, ValidationCode.PHONE_INVALID),
        ("+1 000 000 0000", None, ValidationCode.PHONE_INVALID),
        ("not a phone", None, ValidationCode.PHONE_INVALID),
        ("12", "IN", ValidationCode.PHONE_INVALID),
        ("+999 1234567", None, ValidationCode.PHONE_INVALID),
    ],
)
def test_invalid_phones(raw: str, region: str | None, code: ValidationCode) -> None:
    assert normalize_phone(raw, region).code is code


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ops@example.com", "ops@example.com"),
        (" Ops.Team@Example.COM ", "Ops.Team@example.com"),
        ("a+tag@sub.example.co.in", "a+tag@sub.example.co.in"),
        ("first.last@xn--bcher-kva.example", "first.last@xn--bcher-kva.example"),
        ("o'neil@example.ae", "o'neil@example.ae"),
        ("x@example.xn--p1ai", "x@example.xn--p1ai"),
    ],
)
def test_valid_emails(raw: str, expected: str) -> None:
    assert normalize_email(raw).value == expected


@pytest.mark.parametrize(
    "raw",
    [
        "plainaddress",
        "@example.com",
        "user@",
        "user@@example.com",
        "user@example",
        "user@example.c",
        "user@example.123",
        "user@-example.com",
        "user@example-.com",
        "user@exa_mple.com",
        "user..name@example.com",
        ".user@example.com",
        "user.@example.com",
        "user name@example.com",
        "user@[192.168.0.1]",
        "a" * 65 + "@example.com",
        "user@" + "a" * 250 + ".com",
    ],
)
def test_invalid_emails(raw: str) -> None:
    assert normalize_email(raw).code is ValidationCode.EMAIL_INVALID


def test_empty_email() -> None:
    assert normalize_email("  ").code is ValidationCode.REQUIRED
