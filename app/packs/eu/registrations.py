"""European Union: union-wide customs registrations a trader holds (#218, ADR 0078, ADR 0330).

Sources, accessed 2026-12-04:

- AEO (Authorised Economic Operator, UCC arts. 38-39): customs simplifications (AEOC), security
  and safety (AEOS), or both, whose combined number is "country code followed by letters AEOF and
  the national authorisation number" (DG TAXUD AEO guidelines TAXUD/B2/047/2011 Rev.6, part 1,
  1.I.3). "The period of validity of the AEO authorisation is not limited" (same guidelines,
  part 5), so it doesn't expire; it is monitored and may be suspended or revoked. Irish Revenue's AEO manual
  (11.3) gives the national part as 8 digits, e.g. IEAEOC00005827; other member states' national
  numbers have their own shapes.
  TODO(verify): the national part of an AEO number (1-30 letters or digits accepted).
- REX (registered exporter, for statements on origin): "The number is composed of the ISO country
  code (2 letters), 'REX' (3 letters) and a string of up to 30 alphanumerical characters (letters
  in uppercase)"; "The validity of a registration number is not limited in time" (DG TAXUD,
  Guidance relating to the Registered Exporter System, May 2022, §4 points 2 and 4).
  TODO(verify): the REX number shape (up to 30 letters or digits) and its unlimited validity.
- BTI (binding tariff information, UCC art. 33): a decision "is generally valid for 3 years" and
  may be annulled or revoked before then (European Commission, BTI page); a holder has one per
  product classified, so several at once. The decision reference is recorded as issued.
  TODO(verify): the BTI decision reference shape (EBTI database), so it can be checked.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import RegistrationType, normalize_tax_id
from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed

AEO_GUIDELINES: Final = (
    "https://taxation-customs.ec.europa.eu/system/files/2017-03/aeo_guidelines_en.pdf"
)
AEO_IE_MANUAL: Final = (
    "https://www.revenue.ie/en/tax-professionals/tdm/customs/authorised-economic-operators/"
    "instruction-on-authorised-economic-operators.pdf"
)
REX_GUIDANCE: Final = (
    "https://taxation-customs.ec.europa.eu/system/files/2022-05/"
    "Registered%20Exporter%20System%20(REX)%20-%20Guidance%20document.doc.pdf"
)
REX_PAGE: Final = (
    "https://taxation-customs.ec.europa.eu/online-services/online-services-and-databases-customs/"
    "registered-exporter-rex-system_en"
)
BTI_VALIDITY: Final = "https://taxation-customs.ec.europa.eu/validity-period-bti-decisions_en"
SOURCES: Final = (AEO_GUIDELINES, AEO_IE_MANUAL, REX_GUIDANCE, REX_PAGE, BTI_VALIDITY)

AEO_HINT: Final = (
    "country code + AEOC, AEOS or AEOF + the national authorisation number, e.g. IEAEOC00005827"
)
REX_HINT: Final = "country code + REX + up to 30 letters or digits, e.g. DEREX0123456789"
BTI_HINT: Final = (
    "the BTI decision reference as issued; a decision is valid 3 years, so record its end date"
)

_AEO_RE: Final = re.compile(r"[A-Z]{2}AEO[CSF][A-Z0-9]{1,30}")
_REX_RE: Final = re.compile(r"[A-Z]{2}REX[A-Z0-9]{1,30}")


def _shaped(raw: str, pattern: re.Pattern[str], *, name: str, hint: str) -> Result[str]:
    value = normalize_tax_id(raw)
    if not value:
        return failed(ValidationCode.REQUIRED, field=name)
    if pattern.fullmatch(value) is None:
        return failed(ValidationCode.TAX_ID_FORMAT, name=name, hint=hint)
    return passed(value)


def validate_aeo(raw: str) -> Result[str]:
    """An AEO authorisation number: "ie aeoc 0000 5827" gives "IEAEOC00005827"."""
    return _shaped(raw, _AEO_RE, name="AEO authorisation", hint=AEO_HINT)


def validate_rex(raw: str) -> Result[str]:
    """A REX number: ISO country code, REX, then up to 30 upper-case letters or digits."""
    return _shaped(raw, _REX_RE, name="REX number", hint=REX_HINT)


AEO: Final = RegistrationType(
    "AEO",
    "Authorised Economic Operator (AEO) authorisation",
    validate_aeo,
    hint=AEO_HINT,
    expires=False,
)

REX: Final = RegistrationType(
    "REX",
    "Registered exporter (REX) number",
    validate_rex,
    hint=REX_HINT,
    expires=False,
)

BTI: Final = RegistrationType(
    "BTI",
    "Binding tariff information (BTI) decision",
    hint=BTI_HINT,
    expires=True,
    multiple=True,
)

REGISTRATIONS: Final = (AEO, REX, BTI)
