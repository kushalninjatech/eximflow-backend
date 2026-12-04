"""Mexico: company registrations beyond the RFC (ADR 0078, ticket #143).

Sources, read 2026-12-04. The federal portals (sat.gob.mx, diputados.gob.mx, dof.gob.mx) did not
answer from here, so each text was read on the Internet Archive's copy of the official URL:

- Ley Aduanera art. 59 fr. IV (last reform DOF 19-11-2025): whoever brings goods into or takes
  them out of Mexico must be in the Padrón de Importadores and, where it applies, the Padrón de
  Importadores de Sectores Específicos or the Padrón de Exportadores Sectorial, kept by SAT; this
  requires being in the RFC and up to date with tax obligations. Art. 144 fr. XXXVI lets the
  customs authority suspend a company in any of the three.
  https://www.diputados.gob.mx/LeyesBiblio/pdf/LAdua.pdf (archived 2026-11-15)
- RGCE 2026 Anexo 10 (DOF 14-01-2026): the goods that need the sector padrones, by sector:
  16 import sectors (part I) and 15 export sectors (part II).
  https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rgce/anexos/Anexo10delasRGCEpara2026.pdf
  (archived 2026-11-10)
- SAT, Padrón de Importadores y Exportadores: publishes the "contribuyentes activos y
  suspendidos" in each padrón, and a reinstatement (reincorporación) procedure.
  https://www.sat.gob.mx/minisitio/PadronImportadoresExportadores/index.html (archived 2026-11-27)
- Código Fiscal de la Federación art. 17-D (last reform DOF 09-04-2026): documents filed with the
  tax authority carry a firma electrónica avanzada (SAT's e.firma), whose certificate is valid
  for at most four years from issue; the holder may ask for a new one before it ends.
  https://www.diputados.gob.mx/LeyesBiblio/pdf/CFF.pdf (archived 2026-11-26)

The padrones have no number of their own (they are listed by RFC), so the general padrón records
the RFC, and each sector padrón records the RFC with its sector number ("<RFC> sector 1", one
registration per sector). Registration numbers are unique per workspace across legal entities, so
the RFC keeps two Mexican entities in the same sector apart. Neither a registration type nor a
registration has a status, so a suspension is recorded by ending the registration (valid to) or
archiving it, and a reinstatement by a new registration.
TODO(verify): the padrón registrations (keyed to the RFC, sector numbers of RGCE 2026 Anexo 10,
active or suspended) and the e.firma's four-year certificate, on SAT's live texts.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from app.packs.base import RegistrationType, normalize_tax_id
from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed

# RGCE 2026 Anexo 10, part I: Padrón de Importadores de Sectores Específicos.
IMPORT_SECTORS: Final[Mapping[str, str]] = {
    "1": "Productos químicos",
    "2": "Radiactivos y nucleares",
    "3": "Precursores químicos y químicos esenciales",
    "4": "Armas de fuego y sus partes, refacciones, accesorios y municiones",
    "5": "Explosivos y material relacionado con explosivos",
    "6": (
        "Sustancias químicas, materiales para usos pirotécnicos y artificios relacionados con el "
        "empleo de explosivos"
    ),
    "7": "Las demás armas y accesorios. Armas blancas y accesorios. Explosores",
    "8": "Máquinas, aparatos, dispositivos y artefactos, relacionados con armas y otros",
    "9": "Cigarros",
    "10": "Calzado",
    "11": "Textil y confección",
    "12": "Alcohol etílico",
    "13": "Hidrocarburos y combustibles",
    "14": "Siderúrgico",
    "15": "Productos siderúrgicos",
    "16": "Automotriz",
}

# RGCE 2026 Anexo 10, part II: Padrón de Exportadores Sectorial.
EXPORT_SECTORS: Final[Mapping[str, str]] = {
    "1": "Alcohol, alcohol desnaturalizado y mieles incristalizables",
    "2": "Cerveza",
    "3": "Tequila",
    "4": "Bebidas alcohólicas fermentadas (vinos)",
    "5": "Bebidas alcohólicas destiladas (licores)",
    "6": "Cigarros y tabacos labrados",
    "7": (
        "Bebidas energetizantes, así como concentrados polvos y jarabes para preparar bebidas "
        "energetizantes"
    ),
    "8": "Minerales de hierro y sus concentrados",
    "9": "Oro, plata y cobre",
    "10": "Plásticos",
    "11": "Caucho",
    "12": "Madera y papel",
    "13": "Vidrio",
    "14": "Hierro y acero",
    "15": "Aluminio",
}

# The RFC (3-4 letters, YYMMDD, 3-character homoclave), then the sector number, after
# `normalize_tax_id` dropped the spaces and dashes between them.
_SECTOR_RE: Final = re.compile(r"([A-Z&Ñ]{3,4}\d{6}[0-9A-Z]{3})(?:SECTOR)?0*(\d{1,2})")

PADRON_IMPORTADORES_HINT: Final = (
    "your RFC: the padrón lists importers by RFC; if SAT suspends you (Ley Aduanera art. 144 "
    "fr. XXXVI), set the date it ended or archive the registration"
)
PADRON_SECTORIAL_HINT: Final = (
    "your RFC and the sector number in RGCE Anexo 10 part I (1-16), e.g. ABC010101AB1 sector 1 "
    "for Productos químicos; one registration per sector; if SAT suspends a sector, set the date "
    "it ended or archive it"
)
PADRON_EXPORTADORES_HINT: Final = (
    "your RFC and the sector number in RGCE Anexo 10 part II (1-15), e.g. ABC010101AB1 sector 3 "
    "for Tequila; one registration per sector; if SAT suspends a sector, set the date it ended "
    "or archive it"
)
EFIRMA_HINT: Final = (
    "the certificate's serial number as SAT issued it; a certificate is valid for at most four "
    "years from issue (CFF art. 17-D), so record its expiry"
)


def _validate_rfc(raw: str) -> Result[str]:
    # Imported here: pack.py imports this module to build the pack.
    from app.packs.mx.pack import validate_rfc

    return validate_rfc(raw)


def _sector(raw: str, sectors: Mapping[str, str], *, name: str, hint: str) -> Result[str]:
    """The holder's RFC and a sector of RGCE Anexo 10, as "<RFC> sector <n>" ("ABC010101AB1 1",
    "abc010101ab1-sector 01" and "ABC010101AB1 Sector 1" all give "ABC010101AB1 sector 1")."""
    value = normalize_tax_id(raw)
    if not value:
        return failed(ValidationCode.REQUIRED, field=name)
    match = _SECTOR_RE.fullmatch(value)
    if match is None or match.group(2) not in sectors:
        return failed(ValidationCode.TAX_ID_FORMAT, name=name, hint=hint)
    rfc = _validate_rfc(match.group(1))
    if not rfc.ok or rfc.value is None:
        return failed(ValidationCode.TAX_ID_FORMAT, name=name, hint=hint)
    # An RFC check character that doesn't match the unofficial algorithm stays a warning.
    return passed(f"{rfc.value} sector {match.group(2)}", *rfc.warnings)


def validate_import_sector(raw: str) -> Result[str]:
    return _sector(
        raw,
        IMPORT_SECTORS,
        name="Padrón de importadores de sectores específicos",
        hint="your RFC, then a sector number from 1 to 16 (RGCE Anexo 10 part I)",
    )


def validate_export_sector(raw: str) -> Result[str]:
    return _sector(
        raw,
        EXPORT_SECTORS,
        name="Padrón de exportadores sectorial",
        hint="your RFC, then a sector number from 1 to 15 (RGCE Anexo 10 part II)",
    )


def validate_padron_importadores(raw: str) -> Result[str]:
    """The padrón is keyed to the RFC, so its number is the company's RFC."""
    return _validate_rfc(raw)


PADRON_IMPORTADORES: Final = RegistrationType(
    "PADRON_IMPORTADORES",
    "Padrón de importadores",
    validate_padron_importadores,
    hint=PADRON_IMPORTADORES_HINT,
)
PADRON_SECTORIAL: Final = RegistrationType(
    "PADRON_SECTORIAL",
    "Padrón de importadores de sectores específicos",
    validate_import_sector,
    hint=PADRON_SECTORIAL_HINT,
    multiple=True,
)
PADRON_EXPORTADORES_SECTORIAL: Final = RegistrationType(
    "PADRON_EXPORTADORES_SECTORIAL",
    "Padrón de exportadores sectorial",
    validate_export_sector,
    hint=PADRON_EXPORTADORES_HINT,
    multiple=True,
)
EFIRMA: Final = RegistrationType(
    "EFIRMA",
    "e.firma (FIEL)",
    None,  # the certificate's serial number; no public format was read
    hint=EFIRMA_HINT,
    expires=True,
)

REGISTRATIONS: Final = (
    PADRON_IMPORTADORES,
    PADRON_SECTORIAL,
    PADRON_EXPORTADORES_SECTORIAL,
    EFIRMA,
)
