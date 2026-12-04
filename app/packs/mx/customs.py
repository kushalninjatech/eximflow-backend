"""Mexico: pedimento schemas (export and import) and the manifestación de valor (ADR 0098, #148).

The customs broker (agente or agencia aduanal) or the importer/exporter files the pedimento; we
record what was filed and what customs did. Nothing here files anything, and nothing reaches
VUCEM or the Ventanilla Digital (owner decision, epic #8).

Read on 2026-12-04 (every datum below stays `to_verify` until a customs broker in Mexico signs it
off). sat.gob.mx answered 504 and diputados.gob.mx timed out from here, so each text was read on
the Internet Archive's copy of its official URL (the snapshot is in each source):
- RGCE 2026 Anexo 22, "Instructivo para el llenado del pedimento" (DOF 15-01-2026): encabezado
  fields 1 (NÚM. PEDIMENTO, 15 digits), 3 (CVE. PEDIMENTO), 4 (RÉGIMEN), 6 (TIPO CAMBIO), 8 (ADUANA
  E/S), 15 (RFC), 31 (sección aduanera de despacho, 3 positions), 33 (FECHAS: PAGO); partidas
  fields 2 (FRACCIÓN), 3 (NICO), 4 (VINC.), 5 (MET. VAL.), 13 (VAL. ADU); appendices 1
  (aduana-sección), 2 (claves de pedimento), 11 (métodos de valoración) and 16 (regímenes). The
  later amendments were not read in full: the second one (fifth advance version, DOF 22-09-2026)
  changes appendices 8 and 9 only; the first (DOF 20-05-2026) adds identifier AL to appendix 9
  according to secondary sources.
- RGCE 2026 (DOF 27-12-2025): rule 1.5.1 (manifestación de valor, formato E2, its e-document
  declared in the pedimento), rules 1.9.16-1.9.18 ("número del acuse de valor", the COVE).
- Ley Aduanera (last reform DOF 19-11-2025): art. 43 (pago, mecanismo de selección automatizado,
  delivery of the goods), art. 89 (rectificación).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal
from typing import Final

from app.core.customs_constants import CustomsEffect, FieldKind
from app.packs.customs import (
    DeclarationInput,
    DeclarationIssue,
    DeclarationSchema,
    EventKind,
    FieldSpec,
    FieldValue,
    error,
    warn,
)
from app.packs.facts import Provenance, to_verify
from app.packs.mx.facts import LADUA, LADUA_COPY, sources
from app.validators.result import Result

# Anexo 22 of the RGCE 2026 as published in the DOF (15-01-2026), on SAT's portal.
ANEXO_22: Final = (
    "https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rgce/anexos/"
    "Anexo22delasRGCEpara2026.pdf"
)
ANEXO_22_COPY: Final = (
    "https://web.archive.org/web/20260320064326/https://www.sat.gob.mx/minisitio/"
    "NormatividadRMFyRGCE/documentos2026/rgce/anexos/Anexo22delasRGCEpara2026.pdf"
)
# Second amendment of Anexo 22 (fifth advance version of the DOF 22-09-2026 text): appendices 8, 9.
# Only partly read; the first amendment (DOF 20-05-2026) is known from secondary sources only.
ANEXO_22_AMENDMENT: Final = (
    "https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rgce/anticipadas/"
    "2da_ModificacionAnexo22_2daRMRGCE_2026_QuintaAnticipada.pdf"
)
ANEXO_22_AMENDMENT_COPY: Final = (
    "https://web.archive.org/web/20261112014029/https://www.sat.gob.mx/minisitio/"
    "NormatividadRMFyRGCE/documentos2026/rgce/anticipadas/"
    "2da_ModificacionAnexo22_2daRMRGCE_2026_QuintaAnticipada.pdf"
)
# Reglas Generales de Comercio Exterior para 2026 (DOF 27-12-2025).
RGCE: Final = (
    "https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rgce/rgce/"
    "ReglasGeneralesComercioExteriorpara2026.pdf"
)
RGCE_COPY: Final = (
    "https://web.archive.org/web/20260325022337/https://www.sat.gob.mx/minisitio/"
    "NormatividadRMFyRGCE/documentos2026/rgce/rgce/ReglasGeneralesComercioExteriorpara2026.pdf"
)

# ---------------------------------------------------------------------------------------------
# The pedimento number (Anexo 22, field 1): 15 digits, 2 of the validation year, 2 of the customs
# office of clearance, 4 of the broker's (or importer's, exporter's) patent or authorisation, left
# padded with zeros, 1 that is the last digit of the current year (except a consolidated pedimento
# started the year before or the original of a rectification) and 6 of a sequence per office
# starting at 000001. The groups are printed separated by two spaces, except between the year
# digit and the sequence: "26  47  3001  6000123". Up to two spaces are accepted at each of those
# three places and nowhere else.
# TODO(verify): the 15-digit pedimento number layout and its printed spacing (Anexo 22, field 1).
PEDIMENTO_NUMBER: Final = r"\d{2} {0,2}\d{2} {0,2}\d{4} {0,2}\d{7}"
PEDIMENTO_HINT: Final = (
    "15 digits: year (2), customs office (2), patent (4), last digit of the year and a 6-digit "
    'sequence, e.g. "26 47 3001 6000123"'
)
_PEDIMENTO_RE: Final = re.compile(PEDIMENTO_NUMBER)


def normalise_pedimento_number(raw: str) -> str | None:
    """The 15 digits of a pedimento number typed with or without its printed spaces; None when it
    doesn't have the published layout. The core doesn't apply it to the stored number (it has no
    number-normaliser hook yet), so a spaced number is a warning (`pedimento_number_parts`)."""
    text = raw.strip()
    if not _PEDIMENTO_RE.fullmatch(text):
        return None
    return text.replace(" ", "")


def _pedimento_ref(raw: str) -> tuple[str | None, str | None]:
    number = normalise_pedimento_number(raw)
    if number is None:
        return None, f"Número de pedimento: {PEDIMENTO_HINT}."
    return number, None


# Aduana-sección (Anexo 22 appendix 1): 2 digits for the customs office + 1 for the section, e.g.
# 470 (Aeropuerto Internacional de la Ciudad de México) or 160 (Manzanillo). Only the shape is
# checked; the office list changes by decree.
# TODO(verify): customs office-section codes are 3 digits (Anexo 22 appendix 1).
ADUANA_SECCION: Final = r"\d{3}"
ADUANA_SECCION_HINT: Final = "3 digits: customs office (2) and section (1), e.g. 470"
# Patente or authorisation number: 4 digits, left padded with zeros (Anexo 22, field 1).
PATENTE: Final = r"\d{4}"
# TIGIE fracción arancelaria (8 digits) and NICO (2 digits) (Anexo 22, partidas fields 2 and 3);
# 00000000 for transits and 99999999 for the global complementary pedimento are 8 digits too.
# TODO(verify): partida fracción (8 digits) + NICO (2 digits) and vinculación 0-2 (Anexo 22).
FRACCION: Final = r"\d{8}"
NICO: Final = r"\d{2}"

# Claves de pedimento, Anexo 22 appendix 2 (DOF 15-01-2026), every clave in the order published.
# TODO(verify): the claves de pedimento of Anexo 22 appendix 2 as amended in 2026.
CLAVES_PEDIMENTO: Final[tuple[tuple[str, str], ...]] = (
    # Régimen definitivo
    ("A1", "A1 Importación o exportación definitiva"),
    ("A3", "A3 Regularización de mercancías (importación definitiva)"),
    ("C1", "C1 Importación definitiva a la franja o región fronteriza"),
    ("D1", "D1 Retorno por sustitución"),
    ("GC", "GC Global complementario"),
    ("K1", "K1 Desistimiento de régimen y retorno de mercancías por devolución"),
    ("L1", "L1 Pequeña importación o exportación definitiva"),
    ("P1", "P1 Reexpedición de mercancías de franja o región fronteriza al interior del país"),
    ("S2", "S2 Importación y exportación para retornar en su mismo estado (art. 86 de la Ley)"),
    ("T1", "T1 Importación y exportación por empresas de mensajería y paquetería"),
    ("VF", "VF Importación definitiva de vehículos usados a la franja o región fronteriza norte"),
    ("VU", "VU Importación definitiva de vehículos usados"),
    # Operaciones virtuales
    ("G9", "G9 Transferencia de mercancías de recinto fiscalizado estratégico no colindante"),
    ("V1", "V1 Transferencias de mercancías (virtuales)"),
    ("V2", "V2 Transferencias de mercancías importadas con cuenta aduanera"),
    ("V5", "V5 Transferencias de mercancías de empresas certificadas"),
    ("V6", "V6 Transferencias de mercancías sujetas a cupo"),
    ("V7", "V7 Transferencias del sector azucarero"),
    ("V9", "V9 Transferencias de mercancías por donación"),
    ("VD", "VD Virtuales diversos"),
    # Temporales
    ("AD", "AD Importación temporal para convenciones y congresos internacionales"),
    ("AJ", "AJ Importación y exportación temporal de envases de mercancías"),
    ("BA", "BA Importación y exportación temporal para retornar en su mismo estado"),
    ("BB", "BB Exportación, importación y retornos virtuales"),
    (
        "BC",
        "BC Importación y exportación temporal para eventos culturales, deportivos e investigación",
    ),
    ("BD", "BD Importación y exportación temporal de equipo para filmación"),
    ("BE", "BE Importación y exportación temporal de vehículos de prueba"),
    ("BF", "BF Exportación temporal para exposiciones, convenciones o eventos"),
    (
        "BH",
        "BH Importación temporal de contenedores, aviones, helicópteros, embarcaciones y carros",
    ),
    ("BI", "BI Importación temporal (art. 106, fracción III, inciso e) de la Ley)"),
    ("BM", "BM Exportación temporal para transformación, elaboración o reparación"),
    ("BO", "BO Exportación temporal para reparación o sustitución y retorno al país"),
    ("BP", "BP Importación y exportación temporal de muestras o muestrarios"),
    ("BR", "BR Exportación temporal y retorno de mercancías fungibles"),
    ("H1", "H1 Retorno de mercancías en su mismo estado"),
    ("H8", "H8 Retorno de envases"),
    ("I1", "I1 Importación, exportación y retorno de mercancías elaboradas o transformadas"),
    ("F4", "F4 Cambio de régimen de insumos o de mercancía exportada temporalmente"),
    ("F5", "F5 Cambio de régimen de mercancías de importación temporal a definitiva"),
    ("IN", "IN Importación temporal para transformación, elaboración o reparación (IMMEX)"),
    ("AF", "AF Importación temporal de bienes de activo fijo (IMMEX)"),
    ("RT", "RT Retorno de mercancías (IMMEX)"),
    # Depósito fiscal: almacenes generales de depósito (AGD)
    ("A4", "A4 Introducción para depósito fiscal (AGD)"),
    ("E1", "E1 Extracción de depósito fiscal de bienes para transformación (AGD)"),
    ("E2", "E2 Extracción de depósito fiscal de bienes de activo fijo (AGD)"),
    ("G1", "G1 Extracción de depósito fiscal (AGD)"),
    ("C3", "C3 Extracción de depósito fiscal de franja o región fronteriza (AGD)"),
    ("K2", "K2 Extracción de depósito fiscal por desistimiento o transferencias (AGD)"),
    # Depósito fiscal: locales autorizados para exposiciones internacionales
    ("A5", "A5 Introducción a depósito fiscal en local autorizado"),
    ("E3", "E3 Extracción de depósito fiscal en local autorizado (insumos)"),
    ("E4", "E4 Extracción de depósito fiscal en local autorizado (activo fijo)"),
    ("G2", "G2 Extracción de depósito fiscal en local autorizado para importación definitiva"),
    ("K3", "K3 Extracción de depósito fiscal en local autorizado para retorno o transferencia"),
    # Depósito fiscal: industria automotriz (IA)
    ("F2", "F2 Introducción a depósito fiscal (IA)"),
    ("F3", "F3 Extracción de depósito fiscal (IA)"),
    ("V3", "V3 Extracción de depósito fiscal para retorno o exportación virtual (IA)"),
    ("V4", "V4 Retorno virtual derivado de la constancia de transferencia (IA)"),
    # Depósito fiscal: tiendas libres de impuestos (Duty Free)
    ("F8", "F8 Depósito fiscal de mercancías nacionales en tiendas libres de impuestos"),
    ("F9", "F9 Depósito fiscal de mercancías extranjeras en tiendas libres de impuestos"),
    ("G6", "G6 Informe de extracción de mercancías nacionales vendidas en Duty Free"),
    ("G7", "G7 Informe de extracción de mercancías extranjeras vendidas en Duty Free"),
    ("V8", "V8 Transferencia de mercancías en depósito fiscal de tiendas libres de impuestos"),
    # Transformación en recinto fiscalizado
    ("M1", "M1 Introducción y exportación de insumos (recinto fiscalizado)"),
    ("M2", "M2 Introducción y exportación de maquinaria y equipo (recinto fiscalizado)"),
    ("J3", "J3 Retorno y exportación de insumos elaborados en recinto fiscalizado"),
    # Recintos fiscalizados estratégicos (RFE)
    ("G8", "G8 Reincorporar al mercado nacional (RFE)"),
    ("M3", "M3 Introducción de mercancías (RFE)"),
    ("M4", "M4 Introducción de activo fijo (RFE)"),
    ("M5", "M5 Introducción de mercancía nacional o nacionalizada (RFE)"),
    ("J4", "J4 Retorno de mercancías extranjeras (RFE)"),
    # Tránsitos
    ("T3", "T3 Tránsito interno"),
    ("T6", "T6 Tránsito internacional por territorio extranjero"),
    ("T7", "T7 Tránsito internacional por territorio nacional"),
    ("T9", "T9 Tránsito internacional de transmigrantes"),
    # Otros
    ("R1", "R1 Rectificación de pedimentos"),
    ("CT", "CT Pedimento complementario"),
)

# Regímenes aduaneros, Anexo 22 appendix 16.
# TODO(verify): the regímenes of Anexo 22 appendix 16.
REGIMENES: Final[tuple[tuple[str, str], ...]] = (
    ("IMD", "IMD Definitivo de importación"),
    ("EXD", "EXD Definitivo de exportación"),
    ("ITR", "ITR Temporal de importación para retornar en el mismo estado"),
    ("ITE", "ITE Temporal de importación para elaboración, transformación o reparación (IMMEX)"),
    ("ETR", "ETR Temporal de exportación para retornar en el mismo estado"),
    ("ETE", "ETE Temporal de exportación para elaboración, transformación o reparación"),
    ("DFI", "DFI Depósito fiscal"),
    ("RFE", "RFE Elaboración, transformación o reparación en recinto fiscalizado"),
    ("TRA", "TRA Tránsitos"),
    ("RFS", "RFS Recinto fiscalizado estratégico"),
)

# Métodos de valoración, Anexo 22 appendix 11: 0 is used only on exports.
# TODO(verify): the valuation method codes of Anexo 22 appendix 11.
METODOS_IMPORTACION: Final[tuple[tuple[str, str], ...]] = (
    ("1", "1 Valor de transacción de las mercancías"),
    ("2", "2 Valor de transacción de mercancías idénticas"),
    ("3", "3 Valor de transacción de mercancías similares"),
    ("4", "4 Valor de precio unitario de venta"),
    ("5", "5 Valor reconstruido"),
    ("6", "6 Último recurso"),
)
METODOS_EXPORTACION: Final[tuple[tuple[str, str], ...]] = (
    ("0", "0 Valor comercial (exportación)"),
)
# Vinculación (Anexo 22, partidas field 4).
VINCULACION: Final[tuple[tuple[str, str], ...]] = (
    ("0", "0 No existe vinculación"),
    ("1", "1 Existe vinculación y no afecta el valor en aduana"),
    ("2", "2 Existe vinculación y afecta el valor en aduana"),
)


def _rfc(raw: str) -> tuple[str | None, str | None]:
    """The MX pack's RFC validator (generic RFCs pass as it defines)."""
    # Local import: pack.py imports this module for its declaration types.
    from app.packs.mx.pack import validate_rfc

    return _outcome(validate_rfc(raw))


def _outcome(result: Result[str]) -> tuple[str | None, str | None]:
    return (result.value, None) if result.ok else (None, result.message)


def _rfc_field(label: str) -> FieldSpec:
    return FieldSpec(
        "rfc",
        label,
        FieldKind.TEXT,
        hint="12 (company) or 13 (individual) characters",
        max_length=20,
        normalise=_rfc,
    )


def _choice(key: str, label: str, choices: tuple[tuple[str, str], ...]) -> FieldSpec:
    return FieldSpec(key, label, FieldKind.CHOICE, choices=choices)


def _header_fields(rfc_label: str) -> tuple[FieldSpec, ...]:
    return (
        _choice("clave_pedimento", "Clave de pedimento", CLAVES_PEDIMENTO),
        _choice("regimen", "Régimen", REGIMENES),
        FieldSpec(
            "aduana_seccion",
            "Aduana/sección de entrada o salida",
            FieldKind.TEXT,
            pattern=ADUANA_SECCION,
            hint=ADUANA_SECCION_HINT,
            max_length=3,
        ),
        FieldSpec(
            "patente",
            "Patente o autorización",
            FieldKind.TEXT,
            pattern=PATENTE,
            hint="4 digits, zero padded",
            max_length=4,
        ),
        _rfc_field(rfc_label),
        FieldSpec("tipo_cambio", "Tipo de cambio (MXN por USD)", FieldKind.DECIMAL),
        # Anexo 22 field 33 (FECHAS: PAGO): the date the contributions were paid. A date, not an
        # event: paying isn't clearance, exit or amendment (CustomsEffect).
        FieldSpec("fecha_pago", "Fecha de pago", FieldKind.DATE),
    )


def _line_fields(metodos: tuple[tuple[str, str], ...]) -> tuple[FieldSpec, ...]:
    return (
        FieldSpec(
            "fraccion_arancelaria",
            "Fracción arancelaria (TIGIE)",
            FieldKind.TEXT,
            pattern=FRACCION,
            hint="8 digits",
            max_length=8,
        ),
        FieldSpec("nico", "NICO", FieldKind.TEXT, pattern=NICO, hint="2 digits", max_length=2),
        _choice("metodo_valoracion", "Método de valoración", metodos),
    )


# ---------------------------------------------------------------------------------------------
# Rules


def _year_digits(d: DeclarationInput, number: str) -> Iterable[DeclarationIssue]:
    if d.declaration_date is None:
        return
    year = d.declaration_date.year
    if number[:2] != f"{year % 100:02d}":
        yield warn(
            "number",
            "pedimento_year",
            f"The pedimento number starts with {number[:2]}, the validation year; the "
            f"declaration date is in {year}.",
        )
    if number[8] != str(year % 10):
        yield warn(
            "number",
            "pedimento_year_digit",
            f"The 9th digit of the pedimento number ({number[8]}) is the last digit of the "
            f"year ({year % 10}), except for a consolidated pedimento started the year before "
            "or the original pedimento of a rectification.",
        )


def pedimento_number_parts(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """The number's groups agree with the rest of the pedimento (Anexo 22, field 1)."""
    raw = d.number
    number = normalise_pedimento_number(raw) if raw else None
    if raw is None or number is None:
        return
    if raw.strip() != number:
        # The core stores and compares the number as typed (#148 review): a spaced copy of a
        # stored number isn't caught as a duplicate, and doesn't match an MVE's pedimento.
        yield warn(
            "number",
            "pedimento_spaced",
            f"Enter the pedimento number as its 15 digits, {number}: it is stored as typed, "
            "and a copy with spaces isn't recognised as the same pedimento.",
        )
    if number[9:] == "000000":
        yield error(
            "number",
            "pedimento_sequence",
            "The last 6 digits of the pedimento number are a sequence that starts at 000001.",
        )
    yield from _year_digits(d, number)
    if d.customs_office and number[2:4] != d.customs_office[:2]:
        yield warn(
            "number",
            "pedimento_office",
            f"The pedimento number's customs office ({number[2:4]}) differs from the office of "
            f"clearance {d.customs_office}.",
        )
    patente = d.data.get("patente")
    if isinstance(patente, str) and number[4:8] != patente:
        yield warn(
            "data.patente",
            "pedimento_patente",
            f"The pedimento number's patent ({number[4:8]}) differs from the patent {patente}.",
        )


def rfc_check_character(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """The RFC validator's warning (a check character it can't confirm) shown on the record."""
    from app.packs.mx.pack import validate_rfc

    rfc = d.data.get("rfc")
    if isinstance(rfc, str) and validate_rfc(rfc).warnings:
        yield warn(
            "data.rfc",
            "rfc_check_character",
            f"The RFC {rfc}'s last character doesn't match the published check; confirm it "
            "with the importer or exporter.",
        )


def tariff_lines(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """A NICO goes with its fracción, and both agree with the line's 10-digit tariff code."""
    for ln in d.lines:
        prefix = f"lines.{ln.line_no}.data"
        fraccion, nico = ln.data.get("fraccion_arancelaria"), ln.data.get("nico")
        if isinstance(nico, str) and not isinstance(fraccion, str):
            yield error(
                f"{prefix}.fraccion_arancelaria",
                "fraccion_required",
                "A NICO needs its 8-digit fracción arancelaria.",
            )
            continue
        if isinstance(fraccion, str) and ln.tariff_code:
            code = re.sub(r"\D", "", ln.tariff_code)
            given = fraccion + (nico if isinstance(nico, str) else "")
            if not code.startswith(given):
                yield warn(
                    f"{prefix}.fraccion_arancelaria",
                    "fraccion_differs",
                    f"The fracción and NICO {given} differ from the line's tariff code "
                    f"{ln.tariff_code}.",
                )


def _facts(d: DeclarationInput, effects: frozenset[CustomsEffect]) -> dict[str, FieldValue]:
    """What other modules and the register read: the clave, the régimen and the events."""

    def text(key: str) -> str | None:
        value = d.data.get(key)
        return value if isinstance(value, str) else None

    return {
        "clave_pedimento": text("clave_pedimento"),
        "regimen": text("regimen"),
        "paid": text("fecha_pago") is not None,
        "cleared": CustomsEffect.CLEARED in effects,
        "exited": CustomsEffect.EXITED in effects,
    }


# ---------------------------------------------------------------------------------------------
# Events. Ley Aduanera art. 43: once the pedimento is paid, the goods are presented and the
# automated selection mechanism (the "semáforo") decides whether customs inspects them; with no
# inspection or no irregularity, they are delivered at once (desaduanamiento). Art. 89: the data of
# a pedimento are changed by a rectification (clave R1), which takes a new number (Anexo 22,
# field 1). Exports: the goods leave through the aduana/sección de salida (Anexo 22, field 8).
# TODO(verify): the pedimento events (modulación/desaduanamiento, salida, rectificación).
_MODULADO: Final = EventKind(
    "modulado",
    "Desaduanamiento (mecanismo de selección automatizado)",
    CustomsEffect.CLEARED,
    ref_label="Resultado del semáforo",
)
_RECTIFICACION: Final = EventKind(
    "rectificacion",
    "Rectificación (pedimento clave R1)",
    CustomsEffect.AMENDED,
    ref_label="Número del pedimento de rectificación",
    ref_required=True,
)
# Code "exited" as in the ticket's contract; the name is the Spanish one.
_EXITED: Final = EventKind(
    "exited",
    "Salida de la mercancía del territorio nacional",
    CustomsEffect.EXITED,
    ref_label="Referencia de salida",
)

_NOTES: Final = (
    "Your customs broker (agente o agencia aduanal) files the pedimento; record its number, date "
    "and office of clearance here, the payment date, then the clearance and any rectification.",
)

PEDIMENTO_EXPORT: Final = DeclarationSchema(
    number_label="Número de pedimento",
    number_pattern=PEDIMENTO_NUMBER,
    number_hint=PEDIMENTO_HINT,
    office_label="Aduana/sección de despacho",
    office_pattern=ADUANA_SECCION,
    office_hint=ADUANA_SECCION_HINT,
    office_required_to_file=True,
    # Anexo 22 field 13: the customs value is declared as zero on exports; the commercial value
    # (field 14) is declared instead.
    value_basis=None,
    value_basis_label="Valor comercial",
    value_tolerance=Decimal("1"),
    fields=_header_fields("RFC del exportador"),
    line_fields=_line_fields(METODOS_EXPORTACION),
    events=(_MODULADO, _EXITED, _RECTIFICACION),
    rules=(pedimento_number_parts, rfc_check_character, tariff_lines),
    facts=_facts,
    notes=_NOTES,
)

PEDIMENTO_IMPORT: Final = DeclarationSchema(
    number_label="Número de pedimento",
    number_pattern=PEDIMENTO_NUMBER,
    number_hint=PEDIMENTO_HINT,
    office_label="Aduana/sección de despacho",
    office_pattern=ADUANA_SECCION,
    office_hint=ADUANA_SECCION_HINT,
    office_required_to_file=True,
    value_basis="CIF",
    value_basis_label="Valor en aduana",
    value_tolerance=Decimal("1"),
    fields=(
        *_header_fields("RFC del importador"),
        # RGCE rule 1.5.1 fr. III: the pedimento declares the MVE's e-document.
        FieldSpec("e_document_mve", "e-document de la manifestación de valor", FieldKind.TEXT),
    ),
    line_fields=(
        *_line_fields(METODOS_IMPORTACION),
        _choice("vinculacion", "Vinculación", VINCULACION),
        FieldSpec("valor_aduana", "Valor en aduana (MXN)", FieldKind.DECIMAL),
    ),
    events=(_MODULADO, _RECTIFICACION),
    rules=(pedimento_number_parts, rfc_check_character, tariff_lines),
    facts=_facts,
    notes=_NOTES,
)

# ---------------------------------------------------------------------------------------------
# Manifestación de valor (RGCE rule 1.5.1): whoever imports transmits formato E2 (Anexo 1) through
# the Ventanilla Digital for each operation and declares its e-document in the pedimento; an
# incomplete or inexact one is replaced by a new transmission (fr. V). The COVE ("número del acuse
# de valor", rules 1.9.16-1.9.18) carries the value documents. Formato E2's own fields (Anexo 1)
# were not read: only the references and the valuation keys of the pedimento are recorded.
# TODO(verify): the MVE e-document and COVE shapes, and formato E2's fields (RGCE Anexo 1).
MVE: Final = DeclarationSchema(
    number_label="e-document de la manifestación de valor",
    number_hint="the e-document the Ventanilla Digital returned",
    office_label="Aduana/sección de despacho",
    office_pattern=ADUANA_SECCION,
    office_hint=ADUANA_SECCION_HINT,
    value_basis="CIF",
    value_basis_label="Valor en aduana",
    value_tolerance=Decimal("1"),
    fields=(
        _rfc_field("RFC del importador"),
        FieldSpec(
            "pedimento",
            "Número de pedimento",
            FieldKind.TEXT,
            hint=PEDIMENTO_HINT,
            max_length=25,
            normalise=_pedimento_ref,
        ),
        FieldSpec("acuse_valor", "Número del acuse de valor (COVE)", FieldKind.TEXT, max_length=40),
        _choice("metodo_valoracion", "Método de valoración", METODOS_IMPORTACION),
        _choice("vinculacion", "Vinculación", VINCULACION),
    ),
    events=(
        EventKind(
            "nueva_manifestacion",
            "Nueva manifestación de valor (sustituye a la anterior)",
            CustomsEffect.AMENDED,
            ref_label="e-document de la nueva manifestación",
            ref_required=True,
        ),
    ),
    rules=(rfc_check_character,),
    notes=(
        "The importer transmits the manifestación de valor (formato E2) through the Ventanilla "
        "Digital and keeps it for the periods of CFF art. 30; record its e-document here and "
        "declare it in the import pedimento.",
    ),
)

_ANEXO_22: Final = sources(ANEXO_22, ANEXO_22_COPY, ANEXO_22_AMENDMENT, ANEXO_22_AMENDMENT_COPY)
_EXPERT: Final = "Customs broker (agente aduanal), Mexico: "
# What each datum rests on (TICKET_STANDARD §10, ADR 0230). The register entries MX-PEDIMENTO-* and
# MX-MVE-* in docs/reference/verify_register.yaml carry the same items for the expert.
PROVENANCE: Final[dict[str, Provenance]] = {
    "pedimento_number": to_verify(
        *_ANEXO_22,
        what=(
            f"{_EXPERT}the 15-digit pedimento number (year 2, office 2, patent 4, last digit of "
            "the year 1, sequence 6 from 000001) and its printed spacing (Anexo 22, field 1)."
        ),
    ),
    "claves_pedimento": to_verify(
        *_ANEXO_22,
        what=(
            f"{_EXPERT}the claves de pedimento of Anexo 22 appendix 2 as amended in 2026; the "
            "2026 amendments were not read in full (the first, DOF 20-05-2026, not at all)."
        ),
    ),
    "regimenes": to_verify(
        *_ANEXO_22,
        what=f"{_EXPERT}the regímenes of Anexo 22 appendix 16.",
    ),
    "aduana_seccion": to_verify(
        *_ANEXO_22,
        what=f"{_EXPERT}office-section codes are 3 digits (Anexo 22 appendix 1, fields 8 and 31).",
    ),
    "line_fields": to_verify(
        *_ANEXO_22,
        what=(
            f"{_EXPERT}fracción (8 digits) + NICO (2 digits), valuation methods (appendix 11, 0 "
            "for exports only) and vinculación 0-2 per partida."
        ),
    ),
    "events": to_verify(
        *sources(LADUA, LADUA_COPY, ANEXO_22, ANEXO_22_COPY),
        what=(
            f"{_EXPERT}payment, clearance by the automated selection mechanism (Ley Aduanera "
            "art. 43), exit and rectification with a new number (art. 89) as the pedimento's "
            "events."
        ),
    ),
    "mve": to_verify(
        *sources(RGCE, RGCE_COPY),
        what=(
            f"{_EXPERT}the manifestación de valor (RGCE rule 1.5.1, formato E2): its e-document "
            "and COVE shapes and the fields of formato E2 (Anexo 1)."
        ),
    ),
}
