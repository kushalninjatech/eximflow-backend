"""Country-pack framework (ADR 0003, ADR 0012).

A `CountryPack` is immutable data plus validators: the jurisdiction's tax-id types, national tariff
schedule (digits over HS-6), fiscal-year start, customs declaration types per trade direction,
incentive programmes, default currency and the sources it was built from. The core asks the pack;
it never hard-codes a jurisdiction (CLAUDE.md hard rule 9).

Packs import only `app.core` and `app.validators`. No database, no vendor SDKs.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from app.core.constants import TradeDirection
from app.validators.codes import ValidationCode
from app.validators.hs import validate_hs_code
from app.validators.result import Result, failed, passed, warning

type TaxIdValidator = Callable[[str], Result[str]]


class TaxIdHolder(StrEnum):
    BUSINESS = "business"
    INDIVIDUAL = "individual"
    ANY = "any"


class ChecksumStatus(StrEnum):
    """How much a failed check digit means for this identifier."""

    VERIFIED = "verified"  # published algorithm: a mismatch is an error
    UNOFFICIAL = "unofficial"  # widely used but not published: a mismatch is a warning
    NONE = "none"  # no public check digit: format only


@dataclass(frozen=True, slots=True)
class TaxIdType:
    code: str  # stable key, e.g. "GSTIN", "VAT", "EORI"
    name: str  # display name
    validator: TaxIdValidator
    holder: TaxIdHolder = TaxIdHolder.BUSINESS
    checksum: ChecksumStatus = ChecksumStatus.NONE
    hint: str = ""  # shape description shown in messages
    on_trade_documents: bool = True

    def validate(self, raw: str) -> Result[str]:
        return self.validator(raw)


@dataclass(frozen=True, slots=True)
class TariffSchedule:
    name: str
    import_digits: tuple[int, ...]
    export_name: str | None = None
    export_digits: tuple[int, ...] = ()
    national_chapters: bool = True  # chapters 98/99 reserved for national use

    def digits_for(self, direction: TradeDirection) -> tuple[int, ...]:
        if direction is TradeDirection.EXPORT and self.export_digits:
            return self.export_digits
        return self.import_digits

    def name_for(self, direction: TradeDirection) -> str:
        if direction is TradeDirection.EXPORT and self.export_name:
            return self.export_name
        return self.name


@dataclass(frozen=True, slots=True)
class DeclarationType:
    code: str
    name: str
    direction: TradeDirection
    system: str | None = None


@dataclass(frozen=True, slots=True)
class IncentiveProgram:
    code: str
    name: str
    direction: TradeDirection = TradeDirection.EXPORT


@dataclass(frozen=True, slots=True)
class CountryPack:
    code: str  # ISO alpha-2, "EU", or "_global"
    name: str
    default_currency: str
    fiscal_year_start_month: int  # 1-12, the usual default; tenants may override
    tariff: TariffSchedule
    tax_ids: tuple[TaxIdType, ...] = ()
    declarations: tuple[DeclarationType, ...] = ()
    incentive_programs: tuple[IncentiveProgram, ...] = ()
    customs_systems: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    member_state: str | None = None  # set when an EU member state resolves to the EU pack

    def __post_init__(self) -> None:
        if not 1 <= self.fiscal_year_start_month <= 12:
            raise ValueError("fiscal_year_start_month must be 1-12")

    @property
    def country(self) -> str | None:
        """The ISO country this pack instance serves (None for `_global` and plain `EU`)."""
        if self.member_state:
            return self.member_state
        return self.code if len(self.code) == 2 and self.code != "EU" else None

    def tax_id_type(self, code: str) -> TaxIdType | None:
        key = code.strip().upper()
        return next((t for t in self.tax_ids if t.code == key), None)

    def validate_tax_id(self, type_code: str, raw: str) -> Result[str]:
        t = self.tax_id_type(type_code)
        if t is None:
            return failed(
                ValidationCode.TAX_ID_TYPE_UNKNOWN,
                tax_id_type=type_code.strip().upper(),
                country=self.name,
            )
        return t.validate(raw)

    def validate_tariff_code(
        self, raw: str, direction: TradeDirection = TradeDirection.IMPORT
    ) -> Result[str]:
        return validate_hs_code(
            raw,
            lengths=self.tariff.digits_for(direction),
            schedule=self.tariff.name_for(direction),
            allow_national_chapters=self.tariff.national_chapters,
        )

    def declarations_for(self, direction: TradeDirection) -> tuple[DeclarationType, ...]:
        return tuple(d for d in self.declarations if d.direction is direction)


# ---------------------------------------------------------------------------------------------
# Helpers for writing tax-id validators

_SEPARATORS = re.compile(r"[\s\-./]+")
# Arabic-Indic and Extended (Persian) Arabic-Indic digits -> ASCII (EG, AE, MA documents).
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def normalize_tax_id(raw: str) -> str:
    """Strip spaces, dashes, dots and slashes; ASCII digits; upper-case."""
    return _SEPARATORS.sub("", raw.translate(_DIGITS)).upper()


def check_tax_id(
    raw: str,
    *,
    name: str,
    hint: str,
    pattern: re.Pattern[str],
    checksum: Callable[[str], bool] | None = None,
    checksum_status: ChecksumStatus = ChecksumStatus.VERIFIED,
    bad_prefix: Callable[[str], str | None] | None = None,
    normalize: Callable[[str], str] = normalize_tax_id,
) -> Result[str]:
    """Shared flow: normalise → required → pattern → issued prefix → check digit.

    A checksum failure is an error for VERIFIED algorithms and a warning for UNOFFICIAL ones.
    """
    value = normalize(raw)
    if not value:
        return failed(ValidationCode.REQUIRED, field=name)
    if not pattern.fullmatch(value):
        return failed(ValidationCode.TAX_ID_FORMAT, name=name, hint=hint)
    if bad_prefix is not None:
        prefix = bad_prefix(value)
        if prefix is not None:
            return failed(ValidationCode.TAX_ID_PREFIX, value, name=name, prefix=prefix)
    if checksum is not None and not checksum(value):
        if checksum_status is ChecksumStatus.UNOFFICIAL:
            return passed(value, warning(ValidationCode.TAX_ID_CHECKSUM, name=name))
        return failed(ValidationCode.TAX_ID_CHECKSUM, value, name=name)
    return passed(value)


def first_valid(raw: str, *validators: TaxIdValidator) -> Result[str]:
    """Accept the first validator that passes without warnings; else the most specific outcome:
    a warning-only pass, then a failure past the format stage (prefix/checksum), then the first
    validator's format error."""
    results = [v(raw) for v in validators]
    for r in results:
        if r.ok and not r.warnings:
            return r
    for r in results:
        if r.ok:
            return r
    shallow = {ValidationCode.TAX_ID_FORMAT, ValidationCode.REQUIRED}
    return next((r for r in results if r.code not in shallow), results[0])
