"""Mexico (MX)."""

from __future__ import annotations

import re
from datetime import date
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    ProgrammeKind,
    RecordRetention,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
    check_tax_id,
    normalize_tax_id,
)
from app.packs.facts import Residency
from app.packs.mx.customs import MVE, PEDIMENTO_EXPORT, PEDIMENTO_IMPORT
from app.packs.mx.facts import (
    CALENDAR,
    CCOM,
    CFF,
    CUSTOMS_FILE,
    CUSTOMS_VALUE_RULES,
    DOCUMENT_LANGUAGES,
    E_INVOICE,
    LADUA,
    RETENTION,
    TAX_TREATMENTS,
    TRADE_RECORDS,
)
from app.packs.mx.immex import IMMEX, IVA_IEPS_CERT, PARAMETERS
from app.packs.mx.programmes import PROSEC
from app.packs.mx.registrations import REGISTRATIONS
from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT

# Legal entity: 3 name letters; individual: 4. Then YYMMDD, then 2-character homoclave + check.
RFC_RE = re.compile(r"[A-Z&Ñ]{3,4}\d{6}[0-9A-Z]{3}")
# SAT generic RFCs: general public and foreign residents.
GENERIC_RFCS: Final[frozenset[str]] = frozenset({"XAXX010101000", "XEXX010101000"})
# SAT Annex 3 character values (index = value).
_RFC_ALPHABET: Final = "0123456789ABCDEFGHIJKLMN&OPQRSTUVWXYZ Ñ"


def rfc_check_char(first: str) -> str:
    """Mod 11 over the 11/12 leading characters, left-padded with spaces to 12, weights 13…2."""
    padded = first.rjust(12)
    total = sum(_RFC_ALPHABET.index(c) * (13 - i) for i, c in enumerate(padded))
    return _RFC_ALPHABET[(11 - total) % 11]


def _date_ok(value: str) -> bool:
    digits = value[-9:-3]
    yy, mm, dd = int(digits[:2]), int(digits[2:4]), int(digits[4:])
    try:
        # The century is ambiguous; 2000 is a leap year, so Feb 29 is always representable.
        date(2000 + yy, mm, dd)
    except ValueError:
        return False
    return True


_HINT = "3-4 letters, date YYMMDD, 3-character homoclave"


def validate_rfc(raw: str) -> Result[str]:
    """Registro Federal de Contribuyentes. ~1.5% of issued RFCs carry a check digit that
    doesn't match the published algorithm, so a mismatch is a warning."""
    if normalize_tax_id(raw) in GENERIC_RFCS:
        return passed(normalize_tax_id(raw))
    result = check_tax_id(
        raw,
        name="RFC",
        hint=_HINT,
        pattern=RFC_RE,
        checksum=lambda v: rfc_check_char(v[:-1]) == v[-1],
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )
    if result.ok and result.value is not None and not _date_ok(result.value):
        return failed(ValidationCode.TAX_ID_FORMAT, name="RFC", hint=_HINT)
    return result


# --- #143 MX identity: what a deleted workspace keeps (ADR 0068). The deletion rule counts whole
# years from the issue date, so the Código de Comercio's ten years, which also cover CFF art. 30
# (at most six years and three months from a document's date) and the pedimento's electronic file
# (Ley Aduanera art. 59 fr. V, kept for CFF art. 30's periods), are the rule. It keeps the trade
# records and every document of the pedimento's file, letters of credit and insurance included.
# TODO(verify): ten years from the document's date as the Mexican record retention a deleted
# workspace keeps.
_RECORD_RETENTION: Final = RecordRetention(
    years=10,
    document_types=frozenset((*TRADE_RECORDS, *CUSTOMS_FILE)),
    basis=(
        "Invoices, customs, transport, payment, letter of credit and insurance documents: at "
        "least 10 years (Código de Comercio art. 38); the 5 years from the related return in the "
        "tax code (CFF art. 30), which the pedimento's electronic file follows (Ley Aduanera "
        "art. 59 fr. V), fall within them."
    ),
    sources=(CCOM, CFF, LADUA),
)
# --- end #143

PACK = CountryPack(
    code="MX",
    name="Mexico",
    default_currency="MXN",
    # #143: CFF art. 11, fiscal years are the calendar year (a company starting after 1 January
    # has an irregular first year ending 31 December); read 2026-12-04 on the archived copy of
    # https://www.diputados.gob.mx/LeyesBiblio/pdf/CFF.pdf (last reform DOF 09-04-2026).
    # TODO(verify): January as the fiscal-year start for Mexican companies (CFF art. 11).
    fiscal_year_start_month=1,
    tariff=TariffSchedule(name="TIGIE + NICO", import_digits=(10,), export_digits=(10,)),
    tax_ids=(
        TaxIdType(
            "RFC",
            "Registro Federal de Contribuyentes",
            validate_rfc,
            TaxIdHolder.ANY,
            ChecksumStatus.UNOFFICIAL,
            "12 (company) or 13 (individual) characters",
        ),
    ),
    declarations=(
        # #148: pedimento and MVE schemas (RGCE 2026 Anexo 22, rule 1.5.1).
        DeclarationType(
            "PEDIMENTO_EXPORT", "Pedimento de exportación", EXPORT, "VUCEM", PEDIMENTO_EXPORT
        ),
        DeclarationType(
            "PEDIMENTO_IMPORT", "Pedimento de importación", IMPORT, "VUCEM", PEDIMENTO_IMPORT
        ),
        DeclarationType("MVE", "Manifestación de valor (MVE)", IMPORT, "VUCEM", MVE),
    ),
    customs_value=CUSTOMS_VALUE_RULES,  # --- #148
    incentive_programs=(
        IMMEX,
        PROSEC,  # --- #151: sourced, to verify (programmes.py)
        IncentiveProgram("DRAWBACK", "Draw back (duty refund)", kind=ProgrammeKind.DRAWBACK),
        IVA_IEPS_CERT,
        IncentiveProgram(
            "RFE", "Recinto Fiscalizado Estratégico", IMPORT, kind=ProgrammeKind.RELIEF
        ),
    ),
    parameters=PARAMETERS,
    customs_systems=("VUCEM", "SAAI"),
    notes=(
        "Fiscal year is the calendar year (Código Fiscal de la Federación).",
        "Importers must be in the Padrón de Importadores.",
        "Amended Ley Aduanera in force from 1 Jan 2026 tightens IMMEX controls.",
        # --- #151: no source read states a duty to repatriate or convert export proceeds, and none
        # states that there is none. Banco de México's "Ventas directas de dólares en el mercado"
        # (https://www.banxico.org.mx/mercados/venta-dolares-tipo-cambio-ban.html, read
        # 2026-12-04) says only that the peso has floated freely since 22 December 1994; it is
        # context, not proof of the absence.
        # TODO(verify): no rule makes Mexican exporters repatriate or convert export proceeds.
        "No export-proceeds repatriation rule found (to verify).",
    ),
    sources=(
        "https://www.solucionfactible.com/sfic/capitulos/timbrado/rfc-digito-verificador_en.jsp",
        "https://www.pwc.com/mx/es/impuestos/novedades-fiscales/decreto-reforma-diversas-disposiciones-ley-aduanera.html",
        "https://www.diputados.gob.mx/LeyesBiblio/pdf/LAdua.pdf",
    ),
    residency=Residency(suggested_cells=("us-1",)),
    # --- #143 MX identity
    registrations=REGISTRATIONS,
    calendar=CALENDAR,
    retention=RETENTION,
    record_retention=_RECORD_RETENTION,
    document_languages=DOCUMENT_LANGUAGES,
    # --- end #143
    # --- #151 MX tax
    tax_treatments=TAX_TREATMENTS,
    e_invoice=E_INVOICE,
    # --- end #151
)
