"""Canada: company registrations beyond the Business Number (ADR 0078).

A CRA program account number is the 9-digit Business Number (BN), a 2-letter program identifier
and a 4-digit reference number that tells program accounts of the same type apart, e.g.
"123456789 RT 0001" (CRA, "Program accounts you may need", read 2026-12-04). The accounts are
registrations keyed to the BN, not separate tax ids; the BN part is checked by the pack's BN
validator, so a BN check-digit mismatch stays a warning, as it is for the BN itself.

- RM, import-export program account: a business that imports or exports commercial goods needs
  one (CBSA); since 21 October 2024 the CBSA administers it and new accounts are registered in
  the CARM Client Portal.
  TODO(verify): the RM program account shape is BN + RM + 4 digits and it prints on trade documents.
- RT, GST/HST program account: held by a business that collects GST/HST (CRA).
  TODO(verify): the RT program account shape is BN + RT + 4 digits.
- CARM, CARM Client Portal registration: the business registers with its BN and links its RM
  account; the CBSA describes no separate registration number, so the value is the linked RM
  account.
  TODO(verify): the CARM registration is identified by the RM account linked in the portal.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import RegistrationType, TaxIdValidator, check_tax_id
from app.validators.result import Result, passed

# CRA, the program identifiers and the account number's three parts; read 2026-12-04.
CRA_PROGRAM_ACCOUNTS: Final = (
    "https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/business-registration/"
    "business-number-program-account/need-program-accounts.html"
)
# CBSA, who needs an RM account and registering it in the CARM Client Portal; read 2026-12-04.
CBSA_RM_ACCOUNT: Final = (
    "https://www.canada.ca/en/border-services-agency/services/carm/register-modify-account.html"
)
# CBSA, registering a business in the CARM Client Portal (BN9, RM account); read 2026-12-04.
CBSA_CARM_REGISTER: Final = (
    "https://www.canada.ca/en/border-services-agency/services/carm/register.html"
)

RM_HINT: Final = "9-digit BN + RM + 4 digits, e.g. 123456789RM0001"
RT_HINT: Final = "9-digit BN + RT + 4 digits, e.g. 123456789RT0001"


def _program_account(program: str, name: str, hint: str) -> TaxIdValidator:
    """A validator for one CRA program identifier: the account's shape first, then its BN part
    through the pack's BN validator (its warnings carry over)."""
    pattern = re.compile(rf"\d{{9}}{program}\d{{4}}")

    def validate(raw: str) -> Result[str]:
        shape = check_tax_id(raw, name=name, hint=hint, pattern=pattern)
        if not shape.ok or shape.value is None:
            return shape
        # Imported here: the pack module imports this one for its registrations.
        from app.packs.ca.pack import validate_bn

        bn = validate_bn(shape.value[:9])
        if not bn.ok:
            return bn
        return passed(shape.value, *bn.warnings)

    return validate


validate_rm_account: Final = _program_account("RM", "Import-export program account", RM_HINT)
validate_rt_account: Final = _program_account("RT", "GST/HST program account", RT_HINT)

REGISTRATIONS: Final = (
    RegistrationType(
        "RM",
        "Import-export program account (RM)",
        validate_rm_account,
        hint=RM_HINT,
        on_trade_documents=True,
    ),
    RegistrationType(
        "RT",
        "GST/HST program account (RT)",
        validate_rt_account,
        hint=RT_HINT,
    ),
    RegistrationType(
        "CARM",
        "CARM client portal registration",
        validate_rm_account,
        hint="the RM account linked in the CARM Client Portal, e.g. 123456789RM0001",
    ),
)
