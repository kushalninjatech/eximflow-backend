"""Country-pack framework (ADR 0003, ADR 0012).

A `CountryPack` is immutable data plus validators: the jurisdiction's tax-id types, national tariff
schedule (digits over HS-6), fiscal-year start, customs declaration types per trade direction,
incentive programmes, default currency and the sources it was built from. The core asks the pack;
it never hard-codes a jurisdiction (CLAUDE.md hard rule 9). Pack framework v2 (ADR 0230) adds facts
with provenance: tax treatments, e-invoicing, retention, customs value, advance filings, calendar,
residency, document languages and numbering (`app/packs/facts.py`).

Packs import only `app.core` and `app.validators`. No database, no vendor SDKs.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from app.core.constants import TradeDirection
from app.core.payment_constants import CertificateStatus
from app.packs.facts import (
    AdvanceFiling,
    CustomsValueRule,
    DocumentLanguageRule,
    EInvoiceScheme,
    NumberingRule,
    PackCalendar,
    PackFact,
    Residency,
    RetentionRule,
    TaxTreatment,
)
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
class RealisationPeriod:
    """How long exporters have to realise proceeds, for invoices dated in a window (ADR 0105).
    A period with a `currency` applies only to invoices in that currency and wins over a general
    one for the same date."""

    months: int
    basis: str  # what the period is counted from, in the regulation's words
    sources: tuple[str, ...]
    effective_from: date | None = None  # inclusive; None: since ever
    effective_to: date | None = None  # inclusive; None: until further notice
    currency: str | None = None
    # What still needs a primary source before relying on this row (shown with it).
    verify: str | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.months <= 60:
            raise ValueError("a realisation period is 1-60 months")
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("a period can't end before it starts")

    def applies(self, on: date, currency: str) -> bool:
        if self.currency is not None and self.currency != currency:
            return False
        if self.effective_from is not None and on < self.effective_from:
            return False
        return self.effective_to is None or on <= self.effective_to


# ---------------------------------------------------------------------------------------------
# Realisation certificates (ADR 0104): the pack reads the certificate data a person uploads


@dataclass(frozen=True, slots=True)
class CertificateRow:
    """One certificate as the pack read it from an uploaded file (all values checked)."""

    line_no: int
    number: str
    issued_on: date
    status: CertificateStatus
    currency: str
    amount: Decimal
    realised_on: date
    declaration_ref: str | None = None
    declaration_date: date | None = None
    bill_ref: str | None = None
    port_code: str | None = None
    utilisation: str | None = None
    raw: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RowIssue:
    line_no: int
    code: str  # stable: missing_value, bad_date, bad_amount, bad_currency, ...
    detail: str


@dataclass(frozen=True, slots=True)
class CertificateParse:
    rows: tuple[CertificateRow, ...]
    issues: tuple[RowIssue, ...]


class CertificateFormatError(ValueError):
    """The file's columns aren't the certificate format the pack knows (nothing is imported)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


# (headers, [(line number, cells)]) -> rows and per-line issues; raises CertificateFormatError.
type CertificateReader = Callable[
    [Sequence[str], Sequence[tuple[int, Sequence[str | None]]]], CertificateParse
]


@dataclass(frozen=True, slots=True)
class CertificateFormat:
    name: str  # what people call the certificate ("e-BRC")
    reader: CertificateReader
    # The realisation stage a certificate proves (its number is that stage's reference).
    completes_stage: str
    sources: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RealisationScheme:
    name: str
    stages: tuple[RealisationStage, ...]
    filing_name: str | None = None
    filing_draft: FilingDraftBuilder | None = None
    # Fallback: proceeds realised within this many months of the invoice date (None: no rule).
    deadline_months: int | None = None
    directions: tuple[TradeDirection, ...] = (TradeDirection.EXPORT,)
    notes: tuple[str, ...] = field(default=())
    # Effective-dated periods (ADR 0105); they win over `deadline_months` when one applies.
    periods: tuple[RealisationPeriod, ...] = ()
    # The certificate people import to complete realisation (ADR 0104), if the pack has one.
    certificate: CertificateFormat | None = None

    def __post_init__(self) -> None:
        if not self.stages or self.stages[0].recorded_by is not StageRecorder.PAYMENT:
            raise ValueError("a realisation scheme starts with the payment stage")
        codes = [s.code for s in self.stages]
        if len(codes) != len(set(codes)):
            raise ValueError("realisation stage codes must be unique")
        if self.certificate is not None and self.certificate.completes_stage != codes[-1]:
            raise ValueError("a certificate completes the last realisation stage")

    def stage(self, code: str) -> RealisationStage | None:
        return next((s for s in self.stages if s.code == code), None)

    def index(self, code: str) -> int:
        return next(n for n, s in enumerate(self.stages) if s.code == code)

    def period_for(self, on: date, currency: str) -> RealisationPeriod | None:
        """The period in force on `on` for an invoice in `currency` (currency-specific first)."""
        found = [p for p in self.periods if p.applies(on, currency)]
        specific = [p for p in found if p.currency is not None]
        candidates = specific or found
        return candidates[0] if candidates else None

    def deadline_months_for(self, on: date, currency: str) -> int | None:
        period = self.period_for(on, currency)
        return period.months if period is not None else self.deadline_months


# ---------------------------------------------------------------------------------------------
# Inward remittances (ADR 0104): the bank's message about money received from abroad


@dataclass(frozen=True, slots=True)
class PurposeCode:
    code: str
    name: str
    # The certificate (e-BRC) can be generated from a remittance with this purpose.
    certificate_eligible: bool


@dataclass(frozen=True, slots=True)
class RemittanceScheme:
    name: str  # "Inward remittance message (IRM)"
    short_name: str  # "IRM"
    reference_label: str
    reference_pattern: re.Pattern[str]
    bank_code_label: str
    bank_code_pattern: re.Pattern[str]
    branch_code_label: str
    branch_code_pattern: re.Pattern[str]
    purpose_pattern: re.Pattern[str]
    purpose_codes: tuple[PurposeCode, ...] = ()
    sources: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def purpose(self, code: str) -> PurposeCode | None:
        return next((p for p in self.purpose_codes if p.code == code), None)

    def certificate_eligible(self, code: str | None) -> bool:
        """Unknown or missing purpose codes are not assumed eligible."""
        found = self.purpose(code) if code else None
        return found is not None and found.certificate_eligible


# ---------------------------------------------------------------------------------------------
# Effective-dated parameters a pack publishes (SET-11, ADR 0105)


@dataclass(frozen=True, slots=True)
class PackParameter:
    key: str
    label: str
    value: str
    sources: tuple[str, ...]
    unit: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    applies_to: str | None = None
    verify: str | None = None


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
    # Inward remittance messages people map to invoices and declarations (ADR 0104).
    remittance: RemittanceScheme | None = None
    # Effective-dated parameters shown on SET-11 (ADR 0105).
    parameters: tuple[PackParameter, ...] = ()
    # Pack framework v2 (ADR 0230, `app/packs/facts.py`): facts with provenance. Empty means the
    # pack states nothing yet, never "no such rule".
    tax_treatments: tuple[TaxTreatment, ...] = ()
    e_invoice: tuple[EInvoiceScheme, ...] = ()
    retention: tuple[RetentionRule, ...] = ()
    customs_value: tuple[CustomsValueRule, ...] = ()
    advance_filings: tuple[AdvanceFiling, ...] = ()
    calendar: tuple[PackCalendar, ...] = ()
    residency: Residency | None = None
    document_languages: tuple[DocumentLanguageRule, ...] = ()
    numbering: tuple[NumberingRule, ...] = ()

    def __post_init__(self) -> None:
        if not 1 <= self.fiscal_year_start_month <= 12:
            raise ValueError("fiscal_year_start_month must be 1-12")

    def facts(self) -> Iterator[PackFact]:
        """Every v2 fact the pack states, nested ones (evidence, levies) after their parent."""
        for treatment in self.tax_treatments:
            yield treatment
            if treatment.evidence is not None:
                yield treatment.evidence
        yield from self.e_invoice
        yield from self.retention
        for rule in self.customs_value:
            yield rule
            yield from rule.levies
        yield from self.advance_filings
        yield from self.calendar
        if self.residency is not None:
            yield from self.residency.rules
        yield from self.document_languages
        yield from self.numbering

    def narrowed_to(self, member_state: str) -> CountryPack:
        """The pack with only the union-wide facts and `member_state`'s own (EU pack)."""

        def keep[F: PackFact](facts: tuple[F, ...]) -> tuple[F, ...]:
            return tuple(f for f in facts if f.member_state in (None, member_state))

        residency = self.residency
        return dataclasses.replace(
            self,
            tax_treatments=keep(self.tax_treatments),
            e_invoice=keep(self.e_invoice),
            retention=keep(self.retention),
            customs_value=tuple(
                dataclasses.replace(rule, levies=keep(rule.levies))
                for rule in keep(self.customs_value)
            ),
            advance_filings=keep(self.advance_filings),
            calendar=keep(self.calendar),
            residency=dataclasses.replace(residency, rules=keep(residency.rules))
            if residency is not None
            else None,
            document_languages=keep(self.document_languages),
            numbering=keep(self.numbering),
        )

    def tax_treatment(self, code: str, on: date | None = None) -> TaxTreatment | None:
        """The treatment with this code (in force on `on`, when given)."""
        key = code.strip().upper()
        return next(
            (t for t in self.tax_treatments if t.code == key and (on is None or t.in_force(on))),
            None,
        )

    def e_invoice_scheme(self, code: str, on: date | None = None) -> EInvoiceScheme | None:
        key = code.strip().upper()
        return next(
            (s for s in self.e_invoice if s.code == key and (on is None or s.in_force(on))), None
        )

    def calendar_on(self, on: date) -> PackCalendar | None:
        return next((c for c in self.calendar if c.in_force(on)), None)

    def customs_value_on(self, on: date) -> CustomsValueRule | None:
        return next((r for r in self.customs_value if r.in_force(on)), None)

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
