"""United States: company registrations beyond the EIN (ADR 0078). Sources read 2026-12-04.

- Importer number (CBP Form 5106, 19 CFR 24.5): every importer of record and ultimate consignee
  files Form 5106 with its first formal entry. The number is the IRS employer identification
  number (24.5(b)(1)); a 2-character suffix may be added for each branch office or vessel, numeric,
  alphabetic or both but never I, O or Z, and a blank suffix is assigned "00" (24.5(d)).
  https://www.ecfr.gov/current/title-19/part-24/section-24.5 (read 2026-12-04).
  TODO(verify): importer numbers built on an SSN, or assigned by CBP (24.5(b)(2), (c)).
- Customs bond (CBP Form 301): goods are not released from CBP custody without a single entry or
  continuous bond (19 CFR 142.4(a)). A single transaction bond is effective on the date of the
  transaction, a continuous bond on the date on Form 301 (19 CFR 113.26); per Form 301 a continuous
  bond runs for one year from that date and each succeeding annual period until terminated
  (19 CFR 113.27). https://www.ecfr.gov/current/title-19/part-142/section-142.4,
  https://www.ecfr.gov/current/title-19/part-113/section-113.26,
  https://www.ecfr.gov/current/title-19/part-113/section-113.27 (read 2026-12-04),
  https://www.cbp.gov/sites/default/files/2024-05/cbp_form_301.pdf.
  TODO(verify): the bond number's shape; recorded as issued by the surety.
- FDA food facility registration (21 CFR 1.225, 1.230): facilities that manufacture, process,
  pack or hold food for consumption in the US register before they start, and renew between
  1 October and 31 December of each even-numbered year (1.230(b)). The registration number is
  assigned by FDA. https://www.ecfr.gov/current/title-21/part-1/section-1.225,
  https://www.ecfr.gov/current/title-21/part-1/section-1.230 (read 2026-12-04).
  TODO(verify): the FDA food facility registration number's shape (no FDA page states it).
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import RegistrationType, check_tax_id
from app.validators.result import Result

IMPORTER_NUMBER_NAME: Final = "Importer number"
# The EIN's 9 digits, then an optional 2-character suffix without I, O or Z (19 CFR 24.5(d)).
IMPORTER_NUMBER_RE: Final = re.compile(r"\d{9}(?:[0-9A-HJ-NP-Y]{2})?")


def _bad_ein_prefix(value: str) -> str | None:
    """The EIN part's campus prefix, when the EIN validator refuses it."""
    from app.packs.us.pack import validate_ein  # the pack module imports this one

    return None if validate_ein(value[:9]).ok else value[:2]


def validate_importer_number(raw: str) -> Result[str]:
    """Importer number on CBP Form 5106: the EIN with an optional 2-character branch suffix,
    normalised without separators (`12-3456789-01` -> `12345678901`). A suffix given is kept; a
    missing one is not filled in (CBP assigns `00` itself)."""
    return check_tax_id(
        raw,
        name=IMPORTER_NUMBER_NAME,
        hint="the EIN, 9 digits like 12-3456789, optionally with a 2-character suffix (-01)",
        pattern=IMPORTER_NUMBER_RE,
        bad_prefix=_bad_ein_prefix,
    )


IMPORTER_NUMBER: Final = RegistrationType(
    "IMPORTER_NUMBER",
    "Importer number (CBP Form 5106)",
    validate_importer_number,
    hint="EIN + optional 2-character suffix per branch, like 12-3456789-01",
    multiple=True,
)

CUSTOMS_BOND: Final = RegistrationType(
    "CUSTOMS_BOND",
    "Customs bond",
    hint="bond number as issued by the surety; single transaction or continuous (renews yearly)",
    expires=True,
    multiple=True,
)

FDA_FACILITY: Final = RegistrationType(
    "FDA_FACILITY",
    "FDA food facility registration",
    hint="registration number assigned by FDA; renew Oct-Dec of each even-numbered year",
    expires=True,
    multiple=True,
)

REGISTRATIONS: Final = (IMPORTER_NUMBER, CUSTOMS_BOND, FDA_FACILITY)
