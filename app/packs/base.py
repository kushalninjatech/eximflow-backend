"""Country-pack framework (ADR 0003, ADR 0012).

A `CountryPack` is immutable data plus validators: the jurisdiction's tax-id types, national tariff
schedule (digits over HS-6), fiscal-year start, customs declaration types per trade direction,
incentive programmes, default currency and the sources it was built from. The core asks the pack;
it never hard-codes a jurisdiction (CLAUDE.md hard rule 9).

Packs import only `app.core` and `app.validators`. No database, no vendor SDKs.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from app.core.constants import TradeDirection
from app.validators.codes import ValidationCode
from app.validators.hs import validate_hs_code
from app.validators.result import Result, failed, passed, warning

if TYPE_CHECKING:
    from app.packs.customs import DeclarationSchema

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
    # Fields, shapes, rules and event kinds (ADR 0098); None: the generic schema for the direction.
    schema: DeclarationSchema | None = None


# ---------------------------------------------------------------------------------------------
# Incentive programmes and their blocker rules (ADR 0045)


class BlockerAction(StrEnum):
    """What resolves a blocker. Only `amend_declaration` drafts something (a correction request
    to the customs broker, through Approvals); nothing is ever filed for the tenant."""

    NONE = "none"
    AMEND_DECLARATION = "amend_declaration"


@dataclass(frozen=True, slots=True)
class IncentiveFacts:
    """What a blocker rule may look at: generic facts plus the pack-defined declaration facts."""

    programme: str
    declaration_ref: str | None
    declaration_date: date | None
    # Pack-defined facts from the customs declaration ({"rodtep_claimed": True, ...}).
    declaration: Mapping[str, object]
    invoice_ref: str | None
    invoice_amount: Decimal | None
    invoice_currency: str | None
    realised: bool
    today: date


@dataclass(frozen=True, slots=True)
class Blocker:
    code: str  # stable, lower_snake
    message: str  # shown to the tenant
    action: BlockerAction = BlockerAction.NONE
    # The line the correction request to the broker carries (AMEND_DECLARATION only).
    correction: str | None = None


type IncentiveRule = Callable[[IncentiveFacts], Blocker | None]


@dataclass(frozen=True, slots=True)
class IncentiveProgram:
    code: str
    name: str
    direction: TradeDirection = TradeDirection.EXPORT
    rules: tuple[IncentiveRule, ...] = ()
    # Declaration facts the rules read, for the API to show and accept.
    declaration_fields: tuple[str, ...] = ()

    def blockers(self, facts: IncentiveFacts) -> tuple[Blocker, ...]:
        found = (rule(facts) for rule in self.rules)
        return tuple(b for b in found if b is not None)


# ---------------------------------------------------------------------------------------------
# Realisation of export proceeds (ADR 0045): payment received -> bank advice -> certificate


class StageRecorder(StrEnum):
    PAYMENT = "payment"  # recorded by the system when the payment is matched to the invoice
    PERSON = "person"  # a person records it, with the document's reference


@dataclass(frozen=True, slots=True)
class RealisationStage:
    code: str
    name: str
    recorded_by: StageRecorder = StageRecorder.PERSON
    reference_label: str | None = None
    # Once this stage is recorded, the filing data is drafted (data only, never filed).
    drafts_filing: bool = False


@dataclass(frozen=True, slots=True)
class RealisationFacts:
    invoice_ref: str
    invoice_date: date
    invoice_currency: str
    invoice_amount: Decimal
    realised_amount: Decimal
    realised_on: date
    payment_reference: str | None
    bank_advice_ref: str | None
    declaration_ref: str | None
    declaration_date: date | None
    buyer_name: str
    buyer_country: str | None


type FilingDraftBuilder = Callable[[RealisationFacts], dict[str, str | None]]


@dataclass(frozen=True, slots=True)
class RealisationScheme:
    name: str
    stages: tuple[RealisationStage, ...]
    filing_name: str | None = None
    filing_draft: FilingDraftBuilder | None = None
    # Proceeds must be realised within this many months of the invoice date (None: no rule).
    deadline_months: int | None = None
    directions: tuple[TradeDirection, ...] = (TradeDirection.EXPORT,)
    notes: tuple[str, ...] = field(default=())

    def __post_init__(self) -> None:
        if not self.stages or self.stages[0].recorded_by is not StageRecorder.PAYMENT:
            raise ValueError("a realisation scheme starts with the payment stage")
        codes = [s.code for s in self.stages]
        if len(codes) != len(set(codes)):
            raise ValueError("realisation stage codes must be unique")

    def stage(self, code: str) -> RealisationStage | None:
        return next((s for s in self.stages if s.code == code), None)

    def index(self, code: str) -> int:
        return next(n for n, s in enumerate(self.stages) if s.code == code)


# ---------------------------------------------------------------------------------------------
# Statutory record retention (ADR 0068): which documents a deleted workspace must keep, how long


@dataclass(frozen=True, slots=True)
class RecordRetention:
    """Trade and accounting records the law of the tenant's country requires to be kept. When a
    workspace is deleted, current documents of these types are kept (file + record, nothing else)
    until `years` after they were issued (or received), then removed."""

    years: int
    document_types: frozenset[str]
    basis: str  # the rule, in words, for the deletion screen and the audit
    sources: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not 0 <= self.years <= 30:
            raise ValueError("retention years must be 0-30")

    def retain_until(self, document_type: str, issued: date) -> date | None:
        """The date until which a document must be kept, or None when it needn't be."""
        if self.years == 0 or document_type not in self.document_types:
            return None
        try:
            return issued.replace(year=issued.year + self.years)
        except ValueError:  # 29 February
            return issued.replace(year=issued.year + self.years, day=28)


# Commercial, transport and customs records most jurisdictions require exporters and importers to
# keep. Packs narrow or widen the list.
TRADE_RECORD_TYPES = frozenset(
    {
        "CI",
        "CUSTOMS_DEC",
        "BL",
        "SWB",
        "AWB",
        "CMR",
        "COO",
        "COO_PREF",
        "FREIGHT_INV",
        "PAYMENT_ADVICE",
    }
)


# ---------------------------------------------------------------------------------------------
# Company registrations (ADR 0078): the numbers a business holds in this jurisdiction


@dataclass(frozen=True, slots=True)
class RegistrationType:
    """A registration a company holds (IEC, AD code, LUT, RCMC, AEO...). Tax ids become
    registration types too (`CountryPack.registration_types`), so one screen holds them all."""

    code: str  # stable key, upper-case
    name: str
    # None: free text (an issuer-specific number without a public shape).
    validator: TaxIdValidator | None = None
    hint: str = ""
    # The registration lapses: it carries an expiry date and gets renewal reminders.
    expires: bool = False
    # Printed as the seller's id on trade documents (PI, invoice) when the company holds it.
    on_trade_documents: bool = False
    # Several registrations of this type may be live at once (AD codes, one per port).
    multiple: bool = False

    def validate(self, raw: str) -> Result[str]:
        if self.validator is not None:
            return self.validator(raw)
        value = " ".join(raw.split())
        if not value:
            return failed(ValidationCode.REQUIRED, field=self.name)
        if len(value) > 64:
            return failed(
                ValidationCode.TAX_ID_FORMAT, name=self.name, hint="at most 64 characters"
            )
        return passed(value)


# Accepted in every jurisdiction for registrations the pack doesn't model (free text).
OTHER_REGISTRATION = RegistrationType("OTHER", "Other registration", hint="as issued", expires=True)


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
    # Pack-defined realisation tracking; None when the jurisdiction has none (ADR 0045).
    realisation: RealisationScheme | None = None
    # Statutory record retention; None falls back to the `_global` pack's rule (ADR 0068).
    record_retention: RecordRetention | None = None
    # Registrations beyond the tax ids (ADR 0078): export licences, bank codes, certifications.
    registrations: tuple[RegistrationType, ...] = ()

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

    def registration_types(self) -> tuple[RegistrationType, ...]:
        """Every registration a company can record here: the pack's own types, then its tax ids
        (a tax id with the same code as a pack registration is not repeated), then OTHER."""
        own = {r.code for r in self.registrations}
        from_tax_ids = tuple(
            RegistrationType(
                t.code,
                t.name,
                t.validator,
                hint=t.hint,
                on_trade_documents=t.on_trade_documents and t.holder is not TaxIdHolder.INDIVIDUAL,
            )
            for t in self.tax_ids
            if t.code not in own
        )
        return (*self.registrations, *from_tax_ids, OTHER_REGISTRATION)

    def registration_type(self, code: str) -> RegistrationType | None:
        key = code.strip().upper()
        return next((r for r in self.registration_types() if r.code == key), None)

    def validate_registration(self, type_code: str, raw: str) -> Result[str]:
        r = self.registration_type(type_code)
        if r is None:
            return failed(
                ValidationCode.REGISTRATION_TYPE_UNKNOWN,
                registration_type=type_code.strip().upper(),
                country=self.name,
            )
        return r.validate(raw)

    def declarations_for(self, direction: TradeDirection) -> tuple[DeclarationType, ...]:
        return tuple(d for d in self.declarations if d.direction is direction)

    def incentive_program(self, code: str) -> IncentiveProgram | None:
        key = code.strip().upper()
        return next((p for p in self.incentive_programs if p.code == key), None)

    def realisation_for(self, direction: TradeDirection) -> RealisationScheme | None:
        scheme = self.realisation
        return scheme if scheme is not None and direction in scheme.directions else None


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
