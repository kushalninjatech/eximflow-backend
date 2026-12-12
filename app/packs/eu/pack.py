"""European Union (EU): one pack for the customs union (Union Customs Code), with member-state
overrides for currency and the national VAT format."""

from __future__ import annotations

import dataclasses
from functools import cache, partial

from app.core.constants import TradeDirection
from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    ProgrammeKind,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
)
from app.packs.eu.calendar import MEMBER_STATE_CALENDAR
from app.packs.eu.customs import EXPORT_SCHEMA, IMPORT_SCHEMA
from app.packs.eu.einvoice import MEMBER_STATE_E_INVOICE, MEMBER_STATE_TREATMENTS
from app.packs.eu.facts import (
    ADVANCE_FILINGS,
    CALENDAR,
    CBAM_DECLARANT,
    CUSTOMS_VALUE_RULES,
    E_INVOICE,
    IMPORT_CUSTOMS_VALUE_RULES,
    LOW_VALUE_DUTY,
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.packs.eu.registrations import REGISTRATIONS
from app.packs.eu.relief import INWARD_PROCESSING, PARAMETERS
from app.packs.eu.retention import MEMBER_STATE_RETENTION
from app.packs.eu.vat import (
    MEMBER_STATES,
    NON_EURO_CURRENCIES,
    VAT_RULES,
    validate_eori,
    validate_vat,
    vat_prefix,
)

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
RELIEF = ProgrammeKind.RELIEF

PACK = CountryPack(
    code="EU",
    name="European Union",
    default_currency="EUR",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(
        name="TARIC", import_digits=(10,), export_name="Combined Nomenclature", export_digits=(8,)
    ),
    tax_ids=(
        TaxIdType(
            "VAT",
            "VAT identification number",
            validate_vat,
            TaxIdHolder.ANY,
            ChecksumStatus.VERIFIED,
            "country prefix + national number",
        ),
        TaxIdType(
            "EORI",
            "EORI number",
            validate_eori,
            TaxIdHolder.ANY,
            ChecksumStatus.NONE,
            "country code + up to 15 letters or digits",
        ),
    ),
    declarations=(
        DeclarationType(
            "EXPORT_DECLARATION", "Export declaration (MRN / EAD)", EXPORT, "AES", EXPORT_SCHEMA
        ),
        DeclarationType("EXIT_SUMMARY", "Exit summary declaration", EXPORT),
        DeclarationType(
            "IMPORT_DECLARATION",
            "Customs declaration for release (H1)",
            IMPORT,
            schema=IMPORT_SCHEMA,
        ),
        DeclarationType("ENTRY_SUMMARY", "Entry summary declaration (ENS)", IMPORT, "ICS2"),
        DeclarationType("TRANSIT", "Transit declaration", IMPORT, "NCTS"),
    ),
    incentive_programs=(
        INWARD_PROCESSING,
        IncentiveProgram("OUTWARD_PROCESSING", "Outward processing", EXPORT, kind=RELIEF),
        IncentiveProgram("CUSTOMS_WAREHOUSING", "Customs warehousing", IMPORT, kind=RELIEF),
        IncentiveProgram("END_USE", "End-use relief", IMPORT, kind=RELIEF),
        IncentiveProgram("TEMPORARY_ADMISSION", "Temporary admission", IMPORT, kind=RELIEF),
        IncentiveProgram("FREE_ZONE", "Free zones", IMPORT, kind=RELIEF),
        IncentiveProgram(
            "REPAYMENT_REMISSION",
            "Repayment and remission of duty",
            IMPORT,
            kind=ProgrammeKind.REFUND,
        ),
    ),
    parameters=(*PARAMETERS, *LOW_VALUE_DUTY),  # --- #197 the EUR 3 low-value duty
    registrations=(CBAM_DECLARANT, *REGISTRATIONS),  # --- #197 CBAM declarant; #218 AEO, REX, BTI
    customs_systems=(
        "AES",
        "ICS2",
        "NCTS",
        "EU CSW-CERTEX",
        "national systems (e.g. ATLAS, DELTA)",
    ),
    notes=(
        "CN 8 digits classify exports and intra-EU statistics; TARIC 10 digits classify imports "
        "(national additional codes may follow).",
        "Greece uses the VAT prefix EL but the ISO/EORI code GR. Northern Ireland uses XI.",
        "Bulgaria adopted the euro on 1 January 2026.",
        "Companies may choose a non-calendar financial year in most member states.",
    ),
    sources=(
        "https://ec.europa.eu/taxation_customs/vies/",
        "https://taxation-customs.ec.europa.eu/customs/customs-procedures-import-and-export/customs-operations/economic-operators-registration-and-identification-number-eori_en",
        "https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.pr260101~c830245e42.en.html",
        "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:02013R0952-20221212",
    ),
    # --- #211 member-state e-invoicing: member-state variants appended; narrowing puts each in
    # place of the union row it shadows (`CountryPack.narrowed_to`).
    tax_treatments=(*TAX_TREATMENTS, *MEMBER_STATE_TREATMENTS),
    e_invoice=(*E_INVOICE, *MEMBER_STATE_E_INVOICE),
    retention=(*RETENTION, *MEMBER_STATE_RETENTION),  # --- #218 member-state retention
    # --- #197: each member state's own row (import VAT) after the union-wide one; a member
    # state's pack puts its own first (`for_member_state`).
    customs_value=(*CUSTOMS_VALUE_RULES, *IMPORT_CUSTOMS_VALUE_RULES),
    advance_filings=ADVANCE_FILINGS,
    calendar=(*CALENDAR, *MEMBER_STATE_CALENDAR),  # --- #997 member-state calendars
    residency=RESIDENCY,
)


def _holidays_of(code: str) -> tuple[str, str | None]:
    """Whose public holidays a member state (or XI) observes: ISO country and subdivision."""
    return ("GB", "GB-NIR") if code == "XI" else (code, None)


@cache
def for_member_state(iso2: str) -> CountryPack:
    """The EU pack specialised for one member state (or XI, Northern Ireland): its currency,
    VAT and EORI formats, the union-wide facts plus its own (ADR 0230), and its holidays."""
    code = iso2.upper()
    if code not in MEMBER_STATES and code != "XI":
        raise KeyError(code)
    name = MEMBER_STATES.get(code, "Northern Ireland")
    rule = VAT_RULES[vat_prefix(code)]
    vat = dataclasses.replace(
        PACK.tax_ids[0], validator=partial(validate_vat, member_state=code), hint=rule.hint
    )
    eori = dataclasses.replace(PACK.tax_ids[1], validator=partial(validate_eori, member_state=code))
    country, subdivision = _holidays_of(code)
    pack = PACK.narrowed_to(code)
    return dataclasses.replace(
        pack,
        name=f"European Union ({name})",
        default_currency=NON_EURO_CURRENCIES.get(code, "GBP" if code == "XI" else "EUR"),
        tax_ids=(vat, eori),
        member_state=code,
        # --- #197: the state's own customs value rows (import levies) before the union-wide one,
        # so `customs_value_on` returns them; the union-wide row covers dates they don't.
        customs_value=tuple(sorted(pack.customs_value, key=lambda r: r.member_state is None)),
        # --- #997: the state's own calendar row before the union-wide one (`calendar_on`)
        calendar=tuple(
            dataclasses.replace(c, holiday_country=country, holiday_subdivision=subdivision)
            if c.holiday_country is None
            else c
            for c in sorted(pack.calendar, key=lambda c: c.member_state is None)
        ),
    )
