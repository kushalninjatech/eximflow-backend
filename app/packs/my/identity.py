"""Malaysia: the LHDN tax identification number (TIN) and the registrations a trader holds (#212).
Sources read 2026-12-11, every datum still to verify by an expert (TICKET_STANDARD §10):

- TIN (MyInvois SDK FAQ, https://sdk.myinvois.hasil.gov.my/faq/): "The new prefix for individual
  TIN is now 'IG'"; "Non-Individual TIN (with prefix C, CS, D, F, FA, PT, TA, TC, TN, TR, TP, J &
  LE)"; "a maximum length of 14 characters including the prefix"; "Non-Individual TIN always ends
  with zero '0'". The page states no check digit.
- Business registration number (SSM notice, https://www.ssm.com.my/Lists/Announcement/
  AnnouncementDetails.aspx?ID=134): "12 digit characters for company, business and Limited
  Liability Partnership beginning 11 October 2019"; the old number is shown alongside, e.g.
  201901000005 (1312525-A).
- Dagang Net and MyTradeLink (JKDM export procedure page, https://www.customs.gov.my/en/business/
  import-export/export/export-procedure): "Semua permohonan permit boleh dibuat secara online
  melalui www.mytradelink.gov.my ... tetapi pemohon mesti mendaftar terlebih dahulu secara online
  dengan Dagang Net Technologies SdnBhd di www.dagangnet.com".
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import (
    ChecksumStatus,
    RegistrationType,
    TaxIdType,
    check_tax_id,
    normalize_tax_id,
)
from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed

TIN_FAQ: Final = "https://sdk.myinvois.hasil.gov.my/faq/"
SSM_NOTICE: Final = "https://www.ssm.com.my/Lists/Announcement/AnnouncementDetails.aspx?ID=134"
CUSTOMS_EXPORT_PROCEDURE: Final = (
    "https://www.customs.gov.my/en/business/import-export/export/export-procedure"
)

INDIVIDUAL_PREFIX: Final = "IG"
# TODO(verify): prefixes are the MyInvois FAQ's non-individual list plus E (employer), which only
# the research note (LHDN e-Perkhidmatan) lists: kept, but confirmed by nobody yet.
NON_INDIVIDUAL_PREFIXES: Final = frozenset(
    {"C", "CS", "D", "F", "FA", "PT", "TA", "TC", "TN", "TR", "TP", "J", "LE", "E"}
)
TIN_PREFIXES: Final = frozenset({INDIVIDUAL_PREFIX}) | NON_INDIVIDUAL_PREFIXES
TIN_MAX_LENGTH: Final = 14

TIN_HINT: Final = "letter prefix (IG, C, D, F, PT, ...) and digits, at most 14 characters"
SSM_HINT: Final = "12 digits (YYYY + entity type + sequence), e.g. 201901000005"

# Letters, then digits; the prefix is judged afterwards so an unknown one gets its own error.
TIN_RE: Final = re.compile(r"(?=.{1,14}\Z)([A-Z]{1,2})\d+")
SSM_NEW_RE: Final = re.compile(r"\d{12}")
# TODO(verify): the pre-2019 SSM number (e.g. 1312525-A): digits then one letter, shape assumed
SSM_LEGACY_RE: Final = re.compile(r"\d{5,7}[A-Z]")


def _bad_prefix(value: str) -> str | None:
    match = TIN_RE.fullmatch(value)
    prefix = match.group(1) if match else ""
    return None if prefix in TIN_PREFIXES else prefix


def validate_tin(raw: str) -> Result[str]:
    """The LHDN TIN: a known letter prefix and digits, at most 14 characters; every
    non-individual TIN ends in 0. No check digit is published, so none is checked."""
    name = "Tax identification number (TIN)"
    result = check_tax_id(
        raw,
        name=name,
        hint=TIN_HINT,
        pattern=TIN_RE,
        checksum_status=ChecksumStatus.NONE,
        bad_prefix=_bad_prefix,
    )
    if not result.ok or result.value is None:
        return result
    value = result.value
    individual = value.startswith(INDIVIDUAL_PREFIX) and value[2:].isdigit()
    if not individual and not value.endswith("0"):
        return failed(
            ValidationCode.TAX_ID_FORMAT,
            name=name,
            hint="a non-individual TIN ends in 0 (add a 0 to the end)",
        )
    return result


def validate_ssm_registration(raw: str) -> Result[str]:
    """The SSM business registration number: 12 digits since 11 October 2019; the old number
    (digits and a letter, `1312525-A`) is still accepted and kept as `1312525A`."""
    name = "SSM registration number"
    value = normalize_tax_id(raw)
    if not value:
        return failed(ValidationCode.REQUIRED, field=name)
    if SSM_NEW_RE.fullmatch(value) or SSM_LEGACY_RE.fullmatch(value):
        return passed(value)
    return failed(ValidationCode.TAX_ID_FORMAT, name=name, hint=SSM_HINT)


TIN: Final = TaxIdType(
    "TIN",
    "Tax identification number (LHDN)",
    validate_tin,
    checksum=ChecksumStatus.NONE,
    hint=TIN_HINT,
)

REGISTRATIONS: Final = (
    # TODO(verify): 12-digit shape (SSM notice); legacy shape assumed; entity-type digits unchecked
    RegistrationType(
        "SSM_REGISTRATION",
        "SSM business registration number",
        validate_ssm_registration,
        hint=SSM_HINT,
        on_trade_documents=True,
    ),
    # TODO(verify): Dagang Net Technologies registration is required before e-declarations; the
    # customer id's shape is not published on the pages read, so it is free text
    RegistrationType(
        "DAGANG_NET",
        "Dagang Net registration (customs e-declarations)",
        hint="the Dagang Net Technologies account or customer id as issued",
    ),
    # TODO(verify): MyTradeLink permit applications need a Dagang Net registration first; the
    # account's shape is not published on the pages read, so it is free text
    RegistrationType(
        "MYTRADELINK",
        "MyTradeLink account (import and export permits)",
        hint="the MyTradeLink account or user id as issued",
    ),
)
