"""Pack framework v2 (ADR 0230): what a country pack states about its jurisdiction.

Nine optional, data-only fields on `CountryPack` (`app/packs/base.py`): tax treatments, e-invoice
schemes, record retention, customs value, advance filings, the business calendar, residency,
document languages and numbering. Every fact carries its provenance (`Provenance`): the sources it
was taken from and whether it has been read on a primary source (`verified`) or still needs one
(`to_verify`, with what to check). ADR 0018 posture: a pack loads only facts that are verified or
explicitly marked to verify, and leaves a field empty rather than guessing.

Facts are effective-dated like pack parameters (ADR 0105): `effective_from` / `effective_to`,
inclusive, `None` meaning open-ended. Facts of the EU pack may name the `member_state` they apply
to; `CountryPack.narrowed_to` keeps the union-wide facts and that state's own.

Pure data: this module imports only `app.core`. The core reads these facts through
`GET /country-packs/{code}` and the services named in ADR 0230; it never branches on a country.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, fields
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Final, Literal

from app.core.constants import TradeDirection
from app.core.rules_constants import FactStatus as FactStatus  # re-export; see note below

CODE: Final = re.compile(r"[A-Z][A-Z0-9_]*")
FIELD_KEY: Final = re.compile(r"[a-z][a-z0-9_]*")
ISO_COUNTRY: Final = re.compile(r"[A-Z]{2}")
ISO_SUBDIVISION: Final = re.compile(r"[A-Z]{2}-[A-Z0-9]{1,3}")
LANGUAGE: Final = re.compile(r"[a-z]{2,3}")

# The customs value itself, as a component of a levy's base (`ImportLevy.base`).
CUSTOMS_VALUE: Final = "VALUE"
# A document-language rule about the books and records rather than one document type.
RECORDS: Final = "RECORDS"
# Regional cells a tenant can live in (ADR 0069; GLOBAL_PLAN §5.8). Launch cells first, then the
# cells opened on demand.
KNOWN_CELLS: Final = ("in-1", "eu-1", "us-1", "me-1", "ap-1", "ca-1", "my-1", "au-1", "sa-1")


# ---------------------------------------------------------------------------------------------
# Provenance


# One enum for pack facts and rule-pack facts (#128): two classes with the same name would make
# the OpenAPI schema names module-qualified and drop the public `FactStatus` component.
# VERIFIED: read on a primary source (statute, regulation, gazette, the authority's own guidance).
# TO_VERIFY: a secondary source, prior knowledge, or a modelling assumption; shown as "to verify".


@dataclass(frozen=True, slots=True)
class Provenance:
    """Where a fact comes from. A verified fact cites at least one primary-source URL; a fact to
    verify says what still needs checking."""

    sources: tuple[str, ...]
    status: FactStatus
    verify: str | None = None

    def __post_init__(self) -> None:
        if not self.sources:
            raise ValueError("a fact cites at least one source")
        if any(not s or s != s.strip() for s in self.sources):
            raise ValueError("sources are non-empty and trimmed")
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("sources are listed once")
        if self.status is FactStatus.VERIFIED:
            if self.verify is not None:
                raise ValueError("a verified fact has nothing left to verify")
            if not any(s.startswith("https://") for s in self.sources):
                raise ValueError("a verified fact cites its primary source's https URL")
        elif not (self.verify and self.verify.strip()):
            raise ValueError("a fact to verify says what to check")


def verified(*sources: str) -> Provenance:
    return Provenance(sources, FactStatus.VERIFIED)


def to_verify(*sources: str, what: str) -> Provenance:
    return Provenance(sources, FactStatus.TO_VERIFY, what)


@dataclass(frozen=True, slots=True, kw_only=True)
class PackFact:
    """A fact a pack states, with its provenance and validity window (ADR 0105)."""

    provenance: Provenance
    effective_from: date | None = None  # inclusive; None: since ever
    effective_to: date | None = None  # inclusive; None: until further notice
    # EU pack only: the member state the fact applies to (None: the whole union).
    member_state: str | None = None

    def __post_init__(self) -> None:
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("a fact can't stop applying before it starts")
        if self.member_state is not None and not ISO_COUNTRY.fullmatch(self.member_state):
            raise ValueError("member_state is an ISO alpha-2 code")

    @property
    def status(self) -> FactStatus:
        return self.provenance.status

    def in_force(self, on: date) -> bool:
        if self.effective_from is not None and on < self.effective_from:
            return False
        return self.effective_to is None or on <= self.effective_to


def _code(value: str, what: str) -> None:
    if not CODE.fullmatch(value):
        raise ValueError(f"{what} is UPPER_SNAKE: {value!r}")


def _text(value: str | None, what: str) -> None:
    if value is not None and (not value or value != value.strip()):
        raise ValueError(f"{what} is non-empty and trimmed")


def _unique(values: Iterable[object], what: str) -> None:
    seen = list(values)
    if len(seen) != len(set(seen)):
        raise ValueError(f"{what} are listed once")


# ---------------------------------------------------------------------------------------------
# Shared vocabulary


class Destination(StrEnum):
    """Where the goods or services go, seen from the pack's tax territory."""

    DOMESTIC = "domestic"  # inside the territory
    SPECIAL_ZONE = "special_zone"  # a special economic zone or free zone inside the territory
    UNION = "union"  # another member of the pack's union (EU intra-Community supplies)
    ABROAD = "abroad"  # outside the territory and its union


class StartEvent(StrEnum):
    """What a period (retention, evidence, issuing) is counted from."""

    ISSUE = "issue"  # the record was made, issued or received
    INVOICE_DATE = "invoice_date"
    TIME_OF_SUPPLY = "time_of_supply"
    EARLIER_OF_INVOICE_OR_PAYMENT = "earlier_of_invoice_or_payment"
    EXPORT = "export"  # the goods left the country
    CUSTOMS_CLEARANCE = "customs_clearance"  # release, export permit or clearance
    DECLARATION_ACCEPTANCE = "declaration_acceptance"  # the declaration was accepted/registered
    IMPORT_ENTRY = "import_entry"  # the date of entry (importation)
    TRANSACTION_END = "transaction_end"  # the latest of export, re-export or termination
    CLAIM_PAYMENT = "claim_payment"  # a refund or drawback claim was paid
    END_OF_CALENDAR_YEAR = "end_of_calendar_year"  # 31 December of the record's year
    END_OF_FISCAL_YEAR = "end_of_fiscal_year"  # close of the record's financial year
    END_OF_TAX_YEAR = "end_of_tax_year"
    ANNUAL_RETURN_DUE = "annual_return_due"  # due date of the annual return for the record's year
    FILING_DEADLINE = "filing_deadline"  # statutory deadline of the return the record supports


class DayCount(StrEnum):
    CALENDAR = "calendar"
    WORKING = "working"  # business days of the pack's calendar


@dataclass(frozen=True, slots=True, kw_only=True)
class Deadline:
    """`days` or `months` after `start`. With `end_of_month`, the deadline is the last day of the
    month the period ends in ("by the end of the second month after the month of clearance");
    with `day_of_month`, it is that day of the month the period ends in."""

    start: StartEvent
    rule: str  # the deadline in the source's words
    days: int | None = None
    months: int | None = None
    day_count: DayCount = DayCount.CALENDAR
    end_of_month: bool = False
    # The deadline is this day of the month the period ends in ("by the 25th of the month
    # after"), clamped to the month's last day. Needs `months`; excludes `end_of_month`.
    day_of_month: int | None = None

    def __post_init__(self) -> None:
        _text(self.rule, "a deadline's rule")
        if (self.days is None) == (self.months is None):
            raise ValueError("a deadline counts days or months, not both")
        if (self.days is not None and self.days < 1) or (
            self.months is not None and self.months < 1
        ):
            raise ValueError("a deadline is at least one day or month")
        if self.day_count is DayCount.WORKING and self.days is None:
            raise ValueError("working days are counted in days")
        if self.day_of_month is not None:
            if not 1 <= self.day_of_month <= 31:
                raise ValueError("a deadline's day of the month is 1 to 31")
            if self.months is None:
                raise ValueError("a fixed day of the month needs a deadline in months")
            if self.end_of_month:
                raise ValueError("a deadline is a fixed day of the month or its end, not both")


# ---------------------------------------------------------------------------------------------
# Tax treatments printed on invoices (consumer: invoice-tax, ADR 0231)


class TreatmentKind(StrEnum):
    TAX = "tax"  # how VAT/GST applies to the supply
    EXPORT_CONTROL = "export_control"  # a legend export-control law requires; no tax effect


class TaxEffect(StrEnum):
    # No tax charged and input tax stays recoverable: a zero rate, or an exemption with the right
    # to deduct (EU art. 146).
    ZERO_RATED = "zero_rated"
    EXEMPT = "exempt"  # no tax charged and no right to deduct
    REVERSE_CHARGE = "reverse_charge"  # the customer accounts for the tax
    TAXED = "taxed"  # tax charged (an export on payment of IGST, refunded later)


@dataclass(frozen=True, slots=True, kw_only=True)
class EvidenceRule(PackFact):
    """What proves the treatment, and by when; late evidence usually means tax is due."""

    documents: tuple[str, ...] = ()  # every one of these is needed (CUSTOMS_DEC, BL, ...)
    # Alternatives: the evidence is complete only when every code of at least one set is held
    # too ("the customs declaration and one of these transport documents"). Empty: no choice.
    any_of: tuple[tuple[str, ...], ...] = ()
    deadline: Deadline | None = None
    consequence: str | None = None

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        if not self.documents and not self.any_of:
            raise ValueError("evidence names its documents")
        _unique(self.documents, "evidence documents")
        seen: set[frozenset[str]] = set()
        for option in self.any_of:
            if not option:
                raise ValueError("an evidence alternative names its documents")
            _unique(option, "documents of an evidence alternative")
            if frozenset(option) in seen:
                raise ValueError("evidence alternatives are listed once")
            seen.add(frozenset(option))
            if set(option) & set(self.documents):
                raise ValueError("a document needed in every case isn't repeated in an alternative")
        _text(self.consequence, "an evidence consequence")

    @property
    def codes(self) -> tuple[str, ...]:
        """Every code the rule names: `documents`, then each `any_of` set in order, each once."""
        return tuple(dict.fromkeys((*self.documents, *(c for o in self.any_of for c in o))))

    def complete(self, held: Iterable[str]) -> bool:
        """Every code of `documents` is held and, when there are alternatives, every code of at
        least one of them."""
        have = frozenset(held)
        if not all(code in have for code in self.documents):
            return False
        return not self.any_of or any(all(c in have for c in o) for o in self.any_of)


@dataclass(frozen=True, slots=True, kw_only=True)
class TaxTreatment(PackFact):
    """One way a supply is taxed, with the legend the invoice must print.

    `legend_verbatim`: the legend is the statute's own wording, printed exactly. Otherwise it is
    wording written for EximFlow that cites the provision, where the law asks only for a reference.
    """

    code: str
    name: str
    applies_when: str  # the condition, in words
    legal_basis: str
    destinations: tuple[Destination, ...]
    kind: TreatmentKind = TreatmentKind.TAX
    effect: TaxEffect | None = None
    direction: TradeDirection = TradeDirection.EXPORT
    buyer_registered: bool | None = None  # None: either
    legend: str | None = None
    legend_required: bool = False
    legend_verbatim: bool = False
    # Codes of the seller's registrations (`CountryPack.registration_types`) that must be live.
    required_registrations: tuple[str, ...] = ()
    # Codes of the buyer's tax ids (`CountryPack.tax_ids`) the invoice must carry.
    buyer_ids: tuple[str, ...] = ()
    # Extra invoice fields the law requires with this treatment (lower_snake keys).
    invoice_fields: tuple[str, ...] = ()
    # Code of the pack's e-invoice scheme whose reference the invoice needs, when in scope.
    e_invoice: str | None = None
    evidence: EvidenceRule | None = None
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.code, "a treatment code")
        for value, what in (
            (self.name, "a treatment name"),
            (self.applies_when, "applies_when"),
            (self.legal_basis, "a legal basis"),
            (self.legend, "a legend"),
        ):
            _text(value, what)
        if not self.destinations:
            raise ValueError("a treatment names its destinations")
        _unique(self.destinations, "destinations")
        if (self.kind is TreatmentKind.TAX) != (self.effect is not None):
            raise ValueError("a tax treatment has a tax effect; an export-control legend has none")
        if self.legend_required and not self.legend:
            raise ValueError("a treatment that requires a legend carries it")
        if self.legend_verbatim and not self.legend:
            raise ValueError("a verbatim legend needs its text")
        for code in (*self.required_registrations, *self.buyer_ids):
            _code(code, "a registration or tax-id code")
        if self.e_invoice is not None:
            _code(self.e_invoice, "an e-invoice scheme code")
        if not all(FIELD_KEY.fullmatch(f) for f in self.invoice_fields):
            raise ValueError("invoice fields are lower_snake keys")
        _unique(self.invoice_fields, "invoice fields")


# ---------------------------------------------------------------------------------------------
# E-invoicing and real-time reporting (consumer: invoice-tax records the reference; EximFlow
# never issues, clears or reports an e-invoice itself, GLOBAL_PLAN owner decision 3)


@dataclass(frozen=True, slots=True, kw_only=True)
class EInvoicePhase:
    """From `starts`, the businesses in `scope` must use the scheme. Covered by the scheme's
    provenance."""

    starts: date
    scope: str  # who, in the regulation's words (threshold, sector, registration)
    threshold: Decimal | None = None  # the turnover or revenue figure `scope` refers to
    currency: str | None = None

    def __post_init__(self) -> None:
        _text(self.scope, "a phase scope")
        if (self.threshold is None) != (self.currency is None):
            raise ValueError("a threshold comes with its currency")
        if self.currency is not None and not re.fullmatch(r"[A-Z]{3}", self.currency):
            raise ValueError("a threshold currency is an ISO 4217 code")
        if self.threshold is not None and self.threshold <= 0:
            raise ValueError("a threshold is positive")


@dataclass(frozen=True, slots=True, kw_only=True)
class EInvoiceScheme(PackFact):
    code: str
    name: str
    issued_through: str  # who issues or clears it for the tenant (portal, accredited provider)
    # The supplies whose invoices are in scope, as far as the sources confirm.
    destinations: tuple[Destination, ...]
    reference_label: str | None = None  # what the reference is called ("IRN")
    reference_pattern: re.Pattern[str] | None = None
    phases: tuple[EInvoicePhase, ...] = ()
    issue_deadline: Deadline | None = None
    # Placeholder tax id for a foreign buyer without one (MY "EI00000000020").
    foreign_buyer_id: str | None = None
    # Imports need a self-billed e-invoice from the importer, with this supplier placeholder id.
    self_billed_imports: bool = False
    foreign_supplier_id: str | None = None
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.code, "an e-invoice scheme code")
        _text(self.name, "a scheme name")
        _text(self.issued_through, "issued_through")
        _text(self.reference_label, "a reference label")
        if not self.destinations:
            raise ValueError("a scheme names the supplies it covers")
        _unique(self.destinations, "destinations")
        starts = [p.starts for p in self.phases]
        if starts != sorted(starts) or len(set(starts)) != len(starts):
            raise ValueError("phases are in date order, one per start date")
        if self.foreign_supplier_id is not None and not self.self_billed_imports:
            raise ValueError("a supplier placeholder id belongs to self-billed imports")

    @property
    def covers_exports(self) -> bool:
        return Destination.ABROAD in self.destinations

    @property
    def required_from(self) -> date | None:
        """The first mandatory phase's start, if the scheme is phased in."""
        return self.phases[0].starts if self.phases else None


# ---------------------------------------------------------------------------------------------
# Statutory record retention per record type (consumer: retention-residency, ADR 0233)


@dataclass(frozen=True, slots=True, kw_only=True)
class RetentionRule(PackFact):
    """Keep records of this class `years` after `start`. `document_types` maps the class to the
    product's document types (empty: records the product doesn't hold as documents, e.g. books).
    Where several rules cover a document type, the longest wins."""

    code: str
    name: str  # the record class, in words
    years: int
    start: StartEvent
    legal_basis: str
    document_types: tuple[str, ...] = ()
    direction: TradeDirection | None = None  # None: both directions
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.code, "a retention code")
        _text(self.name, "a record class")
        _text(self.legal_basis, "a legal basis")
        if not 1 <= self.years <= 30:
            raise ValueError("retention is 1-30 years")
        _unique(self.document_types, "document types")
        for code in self.document_types:
            _code(code, "a document type code")


# ---------------------------------------------------------------------------------------------
# Customs value and import levies (consumer: import-core, ADR 0236)


class ValueBasis(StrEnum):
    CIF = "CIF"  # transaction value plus freight and insurance to the place of importation
    CFR = "CFR"  # plus freight, not insurance
    FOB = "FOB"  # transport and insurance from the place of export excluded


# When an `ImportLevy`'s base uplift is waived for goods from `uplift_exempt_origins`: the origin
# alone, or the origin and the export country both (ZA VAT Act s.13(2)(b)).
UpliftExemptWhen = Literal["origin", "origin_and_export"]
UPLIFT_EXEMPT_WHEN: Final = ("origin", "origin_and_export")


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportLevy(PackFact):
    """A duty or tax on imports. Its base is the sum of `base` components: `CUSTOMS_VALUE` or the
    codes of levies listed before it. `rate` is a percentage of the base; None means the tariff
    line's (or entered) rate.

    `base_uplift` adds a percentage of the customs value to this levy's base only (ZA import VAT:
    customs value + 10 %, VAT Act s.13(2)(a)). The uplift is not an amount anyone pays: it never
    becomes a duty line or part of landed cost. Goods from `uplift_exempt_origins` get no uplift:
    when `uplift_exempt_when` is "origin_and_export", the origin and the export country must both
    be in the list; when "origin", the origin alone decides. `levy_base` applies it."""

    code: str
    name: str
    base: tuple[str, ...]
    rate: Decimal | None = None
    recoverable: bool | None = None  # creditable as input tax; None: the pack doesn't say
    base_uplift: Decimal | None = None  # percent of CUSTOMS_VALUE added to this base; 0 < x <= 100
    uplift_exempt_origins: tuple[str, ...] = ()  # ISO alpha-2, unique, upper-case
    uplift_exempt_when: UpliftExemptWhen = "origin_and_export"

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.code, "a levy code")
        _text(self.name, "a levy name")
        if not self.base:
            raise ValueError("a levy names its base")
        _unique(self.base, "base components")
        if self.code in self.base:
            raise ValueError("a levy can't be part of its own base")
        if self.rate is not None and not Decimal(0) <= self.rate <= Decimal(100):
            raise ValueError("a levy rate is a percentage")
        if self.base_uplift is not None:
            if CUSTOMS_VALUE not in self.base:
                raise ValueError("a base uplift needs VALUE in the base")
            if not Decimal(0) < self.base_uplift <= Decimal(100):
                raise ValueError("a base uplift is a percentage above 0 and at most 100")
        if self.uplift_exempt_origins and self.base_uplift is None:
            raise ValueError("exempt origins need a base uplift")
        if not all(ISO_COUNTRY.fullmatch(c) for c in self.uplift_exempt_origins):
            raise ValueError("uplift exempt origins are ISO alpha-2 codes")
        _unique(self.uplift_exempt_origins, "uplift exempt origins")
        if self.uplift_exempt_when not in UPLIFT_EXEMPT_WHEN:
            raise ValueError("uplift_exempt_when is 'origin' or 'origin_and_export'")


def levy_base(
    levy: ImportLevy,
    *,
    customs_value: Decimal,
    earlier: Mapping[str, Decimal],
    origin: str | None,
    export_country: str | None,
) -> Decimal:
    """The amount `levy.rate` applies to: the customs value (if `VALUE` is in the base), plus the
    base uplift unless the goods are exempt, plus the amounts of the earlier levies in the base.
    Exact `Decimal`, no rounding (the caller rounds the levy amount). An unknown origin or export
    country never exempts: the uplift applies."""
    total = Decimal(0)
    for component in levy.base:
        if component == CUSTOMS_VALUE:
            total += customs_value
        elif component in earlier:
            total += earlier[component]
        else:
            raise ValueError(f"levy {levy.code} needs the amount of {component}")
    if levy.base_uplift is not None and not _uplift_exempt(levy, origin, export_country):
        total += customs_value * levy.base_uplift / Decimal(100)
    return total


def _uplift_exempt(levy: ImportLevy, origin: str | None, export_country: str | None) -> bool:
    exempt = levy.uplift_exempt_origins
    if origin not in exempt:
        return False
    return levy.uplift_exempt_when == "origin" or export_country in exempt


@dataclass(frozen=True, slots=True, kw_only=True)
class CustomsValueRule(PackFact):
    basis: ValueBasis
    description: str
    legal_basis: str
    levies: tuple[ImportLevy, ...] = ()
    # Specific (non ad valorem) duty basis where duty isn't charged on value (CH: gross weight).
    specific_duty_basis: str | None = None
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _text(self.description, "a value description")
        _text(self.legal_basis, "a legal basis")
        _text(self.specific_duty_basis, "a specific duty basis")
        known = {CUSTOMS_VALUE}
        for levy in self.levies:
            if not set(levy.base) <= known:
                raise ValueError(f"levy {levy.code} is based on a component not listed before it")
            known.add(levy.code)
        _unique((levy.code for levy in self.levies), "levy codes")


# ---------------------------------------------------------------------------------------------
# Filings due before a transport event (consumers: import-core, calendars, ADRs 0236, 0232)


class TransportMode(StrEnum):
    SEA = "sea"
    AIR = "air"
    ROAD = "road"
    RAIL = "rail"
    INLAND_WATERWAY = "inland_waterway"
    POST = "post"
    ANY = "any"  # every mode not listed separately


class DeadlineEvent(StrEnum):
    """The transport event a filing deadline counts back from, in its port's time zone."""

    LOADING = "loading"  # loading at the port of departure
    DEPARTURE = "departure"
    ARRIVAL = "arrival"  # arrival at the first port or place of entry
    BORDER_ARRIVAL = "border_arrival"  # arrival at the border on the way out
    EXPORT = "export"  # the goods leave the country
    HANDOVER = "handover"  # handed to the carrier or post office


class FilingParty(StrEnum):
    CARRIER = "carrier"
    HOUSE_FILER = "house_filer"  # freight forwarder or consolidator filing house-level data
    IMPORTER = "importer"
    EXPORTER = "exporter"
    REPRESENTATIVE = "representative"  # customs broker or other authorised representative


@dataclass(frozen=True, slots=True, kw_only=True)
class FilingDeadline:
    """`hours_before` the event, or by the end of the day `end_of_day_offset` days from the
    event's day (-1: the day before; 0: the same day). Covered by its filing's provenance."""

    mode: TransportMode
    event: DeadlineEvent
    rule: str  # the deadline in the source's words
    variant: str = "default"  # lower_snake, distinguishes rows of one mode (container, bulk, ...)
    condition: str | None = None  # when the variant applies, in words
    hours_before: int | None = None
    end_of_day_offset: int | None = None
    origins: tuple[str, ...] = ()  # only goods coming from these countries (ISO alpha-2)

    def __post_init__(self) -> None:
        _text(self.rule, "a deadline rule")
        _text(self.condition, "a deadline condition")
        if not FIELD_KEY.fullmatch(self.variant):
            raise ValueError("a deadline variant is lower_snake")
        if (self.hours_before is None) == (self.end_of_day_offset is None):
            raise ValueError("a filing deadline is hours before the event or an end of day")
        if self.hours_before is not None and not 0 <= self.hours_before <= 24 * 30:
            raise ValueError("hours before is 0 to 720")
        if self.end_of_day_offset is not None and not -30 <= self.end_of_day_offset <= 0:
            raise ValueError("an end-of-day offset is 0 to -30 days")
        if not all(ISO_COUNTRY.fullmatch(c) for c in self.origins):
            raise ValueError("origins are ISO alpha-2 codes")
        _unique(self.origins, "origins")


@dataclass(frozen=True, slots=True, kw_only=True)
class AdvanceFiling(PackFact):
    code: str
    name: str
    direction: TradeDirection
    deadlines: tuple[FilingDeadline, ...]
    filed_by: tuple[FilingParty, ...] = ()  # empty: the sources don't say
    system: str | None = None
    applies_to: str | None = None  # which goods, when not all of them
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.code, "a filing code")
        _text(self.name, "a filing name")
        _text(self.system, "a system")
        _text(self.applies_to, "applies_to")
        if not self.deadlines:
            raise ValueError("an advance filing has at least one deadline")
        _unique(((d.mode, d.variant) for d in self.deadlines), "deadline modes and variants")
        _unique(self.filed_by, "filers")


# ---------------------------------------------------------------------------------------------
# Business calendar: weekend and holiday source only (consumer: calendars, ADR 0232)


class Weekday(StrEnum):
    MON = "mon"
    TUE = "tue"
    WED = "wed"
    THU = "thu"
    FRI = "fri"
    SAT = "sat"
    SUN = "sun"


class HolidaySource(StrEnum):
    # vacanza/holidays, MIT, 250 country codes plus subdivisions (https://pypi.org/project/holidays/).
    PYTHON_HOLIDAYS = "python-holidays"


@dataclass(frozen=True, slots=True)
class PackHoliday:
    """A public holiday the `holidays` package lacks (#970)."""

    day: date
    name: str  # non-empty, trimmed

    def __post_init__(self) -> None:
        _text(self.name, "holiday name")


@dataclass(frozen=True, slots=True, kw_only=True)
class PackCalendar(PackFact):
    weekend: tuple[Weekday, ...]
    holiday_source: HolidaySource
    # ISO alpha-2 country whose public holidays apply; None: each EU member state's own.
    holiday_country: str | None
    holiday_subdivision: str | None = None  # ISO 3166-2 (e.g. "GB-NIR"); None: national
    # `holidays` package categories (#818); () = the package default (public)
    holiday_categories: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    # Dates the `holidays` package lacks (#970). For a year the package has no dates for, list
    # the whole gazette for that year: listing any holiday in a year marks the year as known.
    extra_holidays: tuple[PackHoliday, ...] = field(default=(), repr=False)
    # Swapped working days (e.g. a working Saturday): business days even on a weekend or holiday.
    extra_working_days: tuple[date, ...] = field(default=(), repr=False)

    def __repr__(self) -> str:
        # The extras show only when set, so the repr of a fact without them is unchanged (the
        # pack snapshot tests hash it).
        shown = [f for f in fields(self) if f.repr or getattr(self, f.name)]
        body = ", ".join(f"{f.name}={getattr(self, f.name)!r}" for f in shown)
        return f"{type(self).__qualname__}({body})"

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _unique((h.day for h in self.extra_holidays), "extra holiday days")
        _unique(self.extra_working_days, "extra working days")
        if {h.day for h in self.extra_holidays} & set(self.extra_working_days):
            raise ValueError("a day is either a holiday or a working day")
        if not all(re.fullmatch(r"[a-z_]+", c) for c in self.holiday_categories):
            raise ValueError("holiday_categories are lower-case package category names")
        _unique(self.holiday_categories, "holiday categories")
        if not 1 <= len(self.weekend) <= 3:
            raise ValueError("a weekend is one to three days")
        _unique(self.weekend, "weekend days")
        if self.holiday_country is not None and not ISO_COUNTRY.fullmatch(self.holiday_country):
            raise ValueError("holiday_country is an ISO alpha-2 code")
        sub = self.holiday_subdivision
        if sub is not None and not (
            ISO_SUBDIVISION.fullmatch(sub) and sub[:2] == self.holiday_country
        ):
            raise ValueError("holiday_subdivision is ISO 3166-2 within holiday_country")


# ---------------------------------------------------------------------------------------------
# Residency (consumer: retention-residency, ADR 0233)


@dataclass(frozen=True, slots=True, kw_only=True)
class ResidencyRule(PackFact):
    """A rule about where the tenant's records live or how its data may leave the country."""

    code: str
    summary: str
    legal_basis: str
    records_in_country: bool = False  # records must stay in the country unless authorised
    authorisation: str | None = None  # how to get permission to keep them elsewhere
    tenant_duty: str | None = None  # a filing or notice the tenant (as controller) owes

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.code, "a residency code")
        for value, what in (
            (self.summary, "a summary"),
            (self.legal_basis, "a legal basis"),
            (self.authorisation, "an authorisation"),
            (self.tenant_duty, "a tenant duty"),
        ):
            _text(value, what)


@dataclass(frozen=True, slots=True)
class Residency:
    """Where a tenant of this country should live (product plan, GLOBAL_PLAN §5.8, ADR 0069) and
    the legal rules behind it (facts with provenance)."""

    suggested_cells: tuple[str, ...]
    rules: tuple[ResidencyRule, ...] = ()

    def __post_init__(self) -> None:
        if not self.suggested_cells:
            raise ValueError("residency suggests at least one cell")
        _unique(self.suggested_cells, "suggested cells")
        unknown = set(self.suggested_cells) - set(KNOWN_CELLS)
        if unknown:
            raise ValueError(f"unknown cells: {sorted(unknown)}")


# ---------------------------------------------------------------------------------------------
# Document languages and numbering (consumers: doc-languages ADR 0243, invoice-tax ADR 0231)


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentLanguageRule(PackFact):
    document: str  # document type code, or RECORDS for the books and records
    languages: tuple[str, ...]  # required languages, ISO 639 codes
    rule: str
    conclusive: str | None = None  # the language that prevails over translations
    translations_allowed: bool = True

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.document, "a document type code")
        _text(self.rule, "a language rule")
        if not self.languages or not all(LANGUAGE.fullmatch(lang) for lang in self.languages):
            raise ValueError("languages are ISO 639 codes")
        _unique(self.languages, "languages")
        if self.conclusive is not None and self.conclusive not in self.languages:
            raise ValueError("the conclusive language is one of the required ones")


@dataclass(frozen=True, slots=True, kw_only=True)
class NumberingRule(PackFact):
    document: str  # document type code (CI for invoices)
    rule: str
    pattern: re.Pattern[str] | None = None
    max_length: int | None = None
    example: str | None = None

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.document, "a document type code")
        _text(self.rule, "a numbering rule")
        if self.pattern is None and self.max_length is None:
            raise ValueError("a numbering rule has a pattern or a maximum length")
        if self.max_length is not None and self.max_length < 1:
            raise ValueError("a maximum length is positive")
        if self.example is not None and not self.allows(self.example):
            raise ValueError("the example follows the rule")

    def allows(self, number: str) -> bool:
        if self.max_length is not None and len(number) > self.max_length:
            return False
        return self.pattern is None or self.pattern.fullmatch(number) is not None


# --- #21 pack tiers
# "The country has no such rule", stated as a fact (ADR 0300). An empty field means "the pack
# states nothing yet" (ADR 0230 §1); a `NoRule` says the jurisdiction itself has none (no FX
# repatriation rule, no export incentive, no VAT, no statutory invoice numbering...), with its
# provenance, so a pack can reach Deep on that row without inventing a rule.

# The rows of the tier table (`app.packs.coverage.TierRow` values; a test keeps them equal).
NO_RULE_TOPICS: Final = (
    "tax_ids",
    "registrations",
    "invoice_tax",
    "destination",
    "export_declaration",
    "import_declaration",
    "proceeds",
    "incentives",
    "fiscal_year_numbering",
    "retention",
    "residency",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class NoRule(PackFact):
    """The jurisdiction has no rule on `topic` (a tier row), in the source's words."""

    code: str
    topic: str  # a `TierRow` value
    statement: str  # what the country doesn't have, in words ("No export proceeds rule.")

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.code, "a no-rule code")
        if self.topic not in NO_RULE_TOPICS:
            raise ValueError(f"a no-rule topic is a tier row: {self.topic!r}")
        _text(self.statement, "a no-rule statement")


# --- #109 export-control contracts
# Export-control regimes (ADR 0284): the control list a country's licensing authority keeps, the
# shape of its codes and the version in force. Which destinations need a licence is not data here:
# per shipment a person decides it, with a catch-all questionnaire for items not on the list.

# Column widths of `export_control_classifications` / `export_licences` (migration 0355).
EXPORT_CONTROL_REGIME_MAX: Final = 24
EXPORT_CONTROL_CODE_MAX: Final = 32
EXPORT_CONTROL_LIST_VERSION_MAX: Final = 120


@dataclass(frozen=True, slots=True, kw_only=True)
class ExportControlRegime(PackFact):
    """A control list products are classified against: US EAR (ECCN or EAR99), the EU dual-use
    Annex I, the UK Strategic Export Control List, India's SCOMET, China's dual-use list, Japan's
    Appended Table 1, Korea's strategic items.

    `code_pattern` is applied with `re.match` (anchored at the start; end it with `$` to forbid
    trailing text). `not_listed_code` is the regime's own "not on the list" code (EAR99), never
    one the pattern accepts. `general_licences` name the open or general licences usable as a
    licence (UK OGELs, India's GAET); `legend_treatment` is the code of a `TaxTreatment` of kind
    `export_control` whose legend controlled shipments print (the US DCS)."""

    code: str  # "EAR", "EU_DUAL_USE", "UK_SECL", "SCOMET", "CN_DUAL_USE", "JP_ETCO", ...
    name: str
    authority: str  # "BIS", "DGFT", "ECJU", ...
    list_name: str  # "Commerce Control List", "Annex I of Regulation (EU) 2021/821"
    list_version: str  # "Delegated Regulation (EU) 2025/2003", "SCOMET list as on 23 Sep 2025"
    code_pattern: re.Pattern[str]
    not_listed_code: str | None  # "EAR99"; None where the regime has no such code
    general_licences: tuple[str, ...] = ()
    legend_treatment: str | None = None
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        PackFact.__post_init__(self)
        _code(self.code, "a regime code")
        if len(self.code) > EXPORT_CONTROL_REGIME_MAX:
            raise ValueError(f"a regime code is at most {EXPORT_CONTROL_REGIME_MAX} characters")
        for value, what in (
            (self.name, "a regime name"),
            (self.authority, "an authority"),
            (self.list_name, "a list name"),
            (self.list_version, "a list version"),
        ):
            _text(value, what)
        if len(self.list_version) > EXPORT_CONTROL_LIST_VERSION_MAX:
            raise ValueError(
                f"a list version is at most {EXPORT_CONTROL_LIST_VERSION_MAX} characters"
            )
        if not isinstance(self.code_pattern, re.Pattern) or not isinstance(
            self.code_pattern.pattern, str
        ):
            raise ValueError("a code pattern is a compiled str pattern")
        if not self.code_pattern.pattern or self.code_pattern.match("") is not None:
            raise ValueError("a code pattern doesn't accept an empty code")
        if self.not_listed_code is not None:
            _text(self.not_listed_code, "a not-listed code")
            if len(self.not_listed_code) > EXPORT_CONTROL_CODE_MAX:
                raise ValueError(
                    f"a not-listed code is at most {EXPORT_CONTROL_CODE_MAX} characters"
                )
            if self.code_pattern.match(self.not_listed_code) is not None:
                raise ValueError("the not-listed code can't look like a listed one")
        for licence in self.general_licences:
            _text(licence, "a general licence")
        _unique(self.general_licences, "general licences")
        if self.legend_treatment is not None:
            _code(self.legend_treatment, "a legend treatment code")

    def is_listed_code(self, code: str) -> bool:
        """`code` has the shape of an entry on the list (not whether that entry exists)."""
        return len(code) <= EXPORT_CONTROL_CODE_MAX and self.code_pattern.match(code) is not None

    def accepts(self, code: str) -> bool:
        """`code` is a listed code's shape or the regime's not-listed code."""
        return code == self.not_listed_code or self.is_listed_code(code)


# --- end #109
