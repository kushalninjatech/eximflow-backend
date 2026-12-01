"""Phone numbers (E.164 via Google's libphonenumber port) and email address format.

Email is checked for shape only (RFC 5321 length limits, a dotted domain with a letter TLD, no
quoted local parts or IP-literal domains). Deliverability is a separate, side-effecting check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import phonenumbers

from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed


@dataclass(frozen=True, slots=True)
class PhoneNumber:
    e164: str
    region: str | None  # ISO 3166 alpha-2 the number belongs to
    international: str  # display form, e.g. "+91 98xxx xxxxx"


def normalize_phone(raw: str, default_region: str | None = None) -> Result[PhoneNumber]:
    """Parse to E.164. `default_region` (ISO alpha-2) is used when the number has no '+'."""
    text = raw.strip()
    if not text:
        return failed(ValidationCode.REQUIRED, field="Phone number")
    region = default_region.upper() if default_region else None
    try:
        parsed = phonenumbers.parse(text, region)
    except phonenumbers.NumberParseException as exc:
        if (
            exc.error_type == phonenumbers.NumberParseException.INVALID_COUNTRY_CODE
            and not region
            and not text.startswith("+")
        ):
            return failed(ValidationCode.PHONE_REGION_REQUIRED)
        return failed(ValidationCode.PHONE_INVALID)
    if not phonenumbers.is_valid_number(parsed):
        return failed(ValidationCode.PHONE_INVALID)
    return passed(
        PhoneNumber(
            e164=phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164),
            region=phonenumbers.region_code_for_number(parsed),
            international=phonenumbers.format_number(
                parsed, phonenumbers.PhoneNumberFormat.INTERNATIONAL
            ),
        )
    )


_LOCAL_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*$")
_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_TLD_RE = re.compile(r"^(?:[A-Za-z]{2,63}|xn--[A-Za-z0-9-]{1,59})$")


def normalize_email(raw: str) -> Result[str]:
    """Trim and lower-case the domain (local parts are case-sensitive by RFC; we keep them)."""
    text = raw.strip()
    if not text:
        return failed(ValidationCode.REQUIRED, field="Email")
    if text.count("@") != 1 or len(text) > 254:
        return failed(ValidationCode.EMAIL_INVALID)
    local, domain = text.split("@")
    labels = domain.split(".")
    if (
        not local
        or len(local) > 64
        or not _LOCAL_RE.match(local)
        or len(labels) < 2
        or not all(_LABEL_RE.match(label) for label in labels)
        or not _TLD_RE.match(labels[-1])
    ):
        return failed(ValidationCode.EMAIL_INVALID)
    return passed(f"{local}@{domain.lower()}")
