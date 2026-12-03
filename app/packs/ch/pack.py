"""Switzerland (CH): identity, tax ids, the Passar business partner registration, calendar and
residency (ADR 0327). Switzerland is not in the EU pack and never resolves to it. Liechtenstein
(`LI`) is part of the Swiss customs territory, but no primary source was read on its VAT numbers
or holidays (llv.li was unreachable), so it stays on `_global` (ADR 0327, VERIFY register
`CH-LIECHTENSTEIN`). Passar declarations, duties, VAT treatments and retention follow in the
other CH tickets (epic #8)."""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    RegistrationType,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
    check_tax_id,
    normalize_tax_id,
)
from app.packs.ch.facts import CALENDAR, RESIDENCY
from app.validators.checksums import weighted_sum
from app.validators.result import Result

# Primary sources of the identity data below, all read 2026-12-03 (pack `sources` are plain URLs).
# UIDV (SR 431.031) Art. 5: prefix "CHE", a random 8-digit number and a check digit; Art. 8
# para. 2: the VAT suffixes "MWST", "TVA", "IVA", placed after the UID. Read on fedlex's PDF
# export of the version in force on 15 July 2026.
UIDV: Final = (
    "https://fedlex.data.admin.ch/filestore/fedlex.data.admin.ch/eli/cc/2011/81/20260715/"
    "de/pdf-a/fedlex-data-admin-ch-eli-cc-2011-81-20260715-de-pdf-a.pdf"
)
UID_BFS: Final = "https://www.bfs.admin.ch/en/enterprise-identification"
UIDV_COMMENTARY: Final = "https://www.bfs.admin.ch/bfsstatic/dam/assets/241934/master"
UID_ECH_0097: Final = (
    "https://www.ech.ch/sites/default/files/imce/eCH-Dossier/eCH-Dossier_PDF_Publikationen/"
    "Hauptdokument/STAN_d_NUL_2021-07-02_eCH-0097_V5.2.0_Datenstandard%20Unternehmensidentifikation.pdf"
)
VAT_ESTV: Final = "https://www.estv.admin.ch/de/unternehmens-identifikationsnummer-uid"
PASSAR_IMPORT: Final = "https://www.bazg.admin.ch/en/passar-import"
PASSAR_BP_ID: Final = "https://www.bazg.admin.ch/de/passar-abloesung-zaz-konto-durch-gp-id"
TARES: Final = "https://www.bazg.admin.ch/dam/en/sd-web/PRbwTdyrELd5/a_brief_guide_totares.pdf"
# TODO(verify): Liechtenstein. The 1923 customs treaty makes it part of the Swiss customs
# territory. Whether it issues its own VAT numbers and sets its own holidays is unconfirmed (no
# primary source: llv.li returned 403), so `LI` stays on `_global` (registry), as the ticket asks
# when no source confirms it, rather than resolving to this pack.
LI_CUSTOMS_TREATY: Final = (
    "https://fedlex.data.admin.ch/filestore/fedlex.data.admin.ch/eli/cc/39/551_565_576/20260916/"
    "de/pdf-a/fedlex-data-admin-ch-eli-cc-39-551_565_576-20260916-de-pdf-a.pdf"
)

UID_NAME: Final = "UID (Unternehmens-Identifikationsnummer)"
UID_RE: Final = re.compile(r"CHE\d{9}")
UID_HINT: Final = "CHE + 9 digits, e.g. CHE-123.456.789"
# eCH-0097 §2.4.2: weights 5, 4, 3, 2, 7, 6, 5, 4 on the first eight digits.
# TODO(verify): the UID check digit weights. The BFS names "Modulo 11" but publishes no weights;
# these come from eCH-0097 (repealed), so a mismatch only warns until an expert confirms them.
UID_WEIGHTS: Final = (5, 4, 3, 2, 7, 6, 5, 4)

VAT_NAME: Final = "VAT number (MWST/TVA/IVA)"
VAT_SUFFIXES: Final = ("MWST", "TVA", "IVA")
VAT_RE: Final = re.compile(r"CHE\d{9}(?:MWST|TVA|IVA)")
VAT_HINT: Final = "UID + MWST, TVA or IVA, e.g. CHE-123.456.789 MWST"
# A unit in both the commercial register and the VAT register carries both suffixes, the
# commercial register's first and in the same language (UIDV Art. 8 commentary): HR/MWST
# (German), RC/TVA (French), RC/IVA (Italian). The VAT number is the UID + the VAT suffix.
_BOTH_REGISTERS: Final = {"HRMWST": "MWST", "RCTVA": "TVA", "RCIVA": "IVA"}

PASSAR_BP_NAME: Final = "Passar business partner ID (BAZG ePortal)"
# TODO(verify): the Passar business partner ID's format. BAZG names the BP ID (GP-ID) created at
# ePortal registration but publishes no shape, so it is kept as free text.
PASSAR_BP_HINT: Final = "The business partner ID (BP ID) shown in the BAZG ePortal"


def uid_check_digit(eight: str) -> int | None:
    """The UID check digit of the first eight digits: modulus 11 of the weighted sum, subtracted
    from 11 (a remainder of 0 gives 0). None when the result is 10: such a number is never issued
    (eCH-0097 §2.4.2)."""
    digit = (11 - weighted_sum(eight, UID_WEIGHTS) % 11) % 11
    return None if digit == 10 else digit


def uid_check(value: str) -> bool:
    """True when the ninth digit of a normalised UID (or VAT number) matches its check digit."""
    digits = value[3:12]
    expected = uid_check_digit(digits[:8])
    return expected is not None and int(digits[8]) == expected


def validate_uid(raw: str) -> Result[str]:
    """Swiss UID, normalised to "CHE" + 9 digits (displayed CHE-123.456.789).

    Structure: UIDV Art. 5 (prefix "CHE", a randomly allocated 8-digit number, a check digit) and
    the BFS's enterprise identification page. The BFS commentary on UIDV Art. 5 names the check
    digit "Modulo 11" and gives CHE-999.999.996 as an example, but the BFS does not publish the
    weights; they come from the eCH-0097 data standard (§2.4.2, version 5.2.0, now repealed). So a
    mismatch, or a check digit of 10, is a warning (ChecksumStatus.UNOFFICIAL)."""
    return check_tax_id(
        raw,
        name=UID_NAME,
        hint=UID_HINT,
        pattern=UID_RE,
        checksum=uid_check,
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


def _vat_normalize(raw: str) -> str:
    value = normalize_tax_id(raw)
    for both, suffix in _BOTH_REGISTERS.items():
        if value.endswith(both):
            return value.removesuffix(both) + suffix
    return value


def validate_vat(raw: str) -> Result[str]:
    """Swiss VAT number: the UID followed by "MWST" (or "TVA", "IVA"), with or without a space;
    normalised to "CHE123456789MWST" with the suffix as given. ESTV: "Die MWST-Nummer setzt sich
    zusammen aus der UID mit dem Zusatz «MWST»"; the suffix may be TVA or IVA, the English "VAT"
    is not allowed (UIDV Art. 8). The combined form for a unit also in the commercial register
    (HR/MWST, RC/TVA, RC/IVA) keeps only the VAT suffix. The UID's check digit applies to the
    digits (UNOFFICIAL, see `validate_uid`)."""
    return check_tax_id(
        raw,
        name=VAT_NAME,
        hint=VAT_HINT,
        pattern=VAT_RE,
        checksum=uid_check,
        checksum_status=ChecksumStatus.UNOFFICIAL,
        normalize=_vat_normalize,
    )


PACK = CountryPack(
    code="CH",
    name="Switzerland",
    default_currency="CHF",
    # TODO(verify): the Swiss fiscal year start. The Code of Obligations (SR 220, Art. 958
    # para. 3) refers to the business year without fixing its start, and no provision of it ties
    # the business year to the calendar year; the calendar year is common and is the default.
    fiscal_year_start_month=1,
    tariff=TariffSchedule(
        name="Swiss customs tariff (Tares)",
        import_digits=(8,),
        export_digits=(8,),
    ),
    tax_ids=(
        TaxIdType(
            "UID",
            UID_NAME,
            validate_uid,
            TaxIdHolder.BUSINESS,
            ChecksumStatus.UNOFFICIAL,
            UID_HINT,
        ),
        TaxIdType(
            "VAT",
            VAT_NAME,
            validate_vat,
            TaxIdHolder.BUSINESS,
            ChecksumStatus.UNOFFICIAL,
            VAT_HINT,
            on_trade_documents=True,
        ),
    ),
    registrations=(
        RegistrationType(
            "PASSAR_BP",
            PASSAR_BP_NAME,
            None,
            hint=PASSAR_BP_HINT,
            on_trade_documents=False,
        ),
    ),
    notes=(
        "Switzerland has no EORI number: companies register once in the BAZG ePortal as a "
        "business partner, and the business partner ID (BP ID) identifies them in Passar.",
        "The VAT number is the UID followed by MWST, TVA or IVA (e.g. CHE-123.456.789 MWST).",
        "Companies choose their business year; the calendar year is the default here.",
        "Liechtenstein is part of the Swiss customs territory but is not covered by this pack: "
        "its VAT number format and holidays are not yet confirmed from a primary source.",
    ),
    sources=(
        UIDV,
        UID_BFS,
        UIDV_COMMENTARY,
        UID_ECH_0097,
        VAT_ESTV,
        PASSAR_IMPORT,
        PASSAR_BP_ID,
        TARES,
        LI_CUSTOMS_TREATY,
    ),
    calendar=CALENDAR,
    residency=RESIDENCY,
)
