"""Türkiye (TR): tax ids, MERSIS, calendar, residency, document languages and record retention
(ADR 0328). Customs, KDV treatments, e-Fatura, proceeds and reliefs come in later TR tickets."""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import (
    TRADE_RECORD_TYPES,
    ChecksumStatus,
    CountryPack,
    RecordRetention,
    RegistrationType,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
    check_tax_id,
)
from app.packs.tr.facts import (
    CALENDAR,
    DOCUMENT_LANGUAGES,
    RESIDENCY,
    RETENTION,
    TTK_6102,
    VUK_213,
)
from app.validators.result import Result

VKN_RE: Final = re.compile(r"\d{10}")
TCKN_RE: Final = re.compile(r"[1-9]\d{10}")
MERSIS_RE: Final = re.compile(r"\d{16}")

# The check-digit algorithms of the VKN and the TCKN: Annex C (EK-C) of the Vergi Denetim Kurulu
# Baskanligi guide "IHD Sahte Belge Kullanimi - SBK Teknik Kilavuzu", read 2026-12-03 on a copy
# hosted by the Tekirdağ chamber of accountants. Neither GİB nor NVİ publishes them: NVİ says the
# TCKN algorithm "is shared with other public institutions", and the guide itself says a failed
# check must only warn. Hence ChecksumStatus.UNOFFICIAL: a mismatch warns, never blocks.
# TODO(verify): GİB's own VKN check-digit algorithm and NVİ's TCKN rules (first digit, both check
# digits); flip to VERIFIED only when they publish them.
CHECK_DIGIT_GUIDE: Final = (
    "https://www.tekirdagsmmmo.org.tr/upload2019/files/GIB/IHD/"
    "IHD%20-%20SBK%20Mod_l_%20Teknik%20K_lavuzu.pdf"
)
NVI_TCKN: Final = "https://www.nvi.gov.tr/tokat/tc-kimlik-no-islemleri"
MERSIS_FAQ: Final = "https://ticaret.gov.tr/ic-ticaret/sikca-sorulan-sorular/ticaret-sicili"


def vkn_check_digit(first9: str) -> int:
    """The VKN's 10th digit from its first nine (guide, Annex C.1). Counting positions i = 0..8
    from the left: t = (digit + 9 - i) mod 10; a t of 0 adds 0, otherwise p = t * 2^(9 - i) mod 9
    (a p of 0 counts as 9) is added; the check digit is (10 - sum mod 10) mod 10."""
    total = 0
    for i, ch in enumerate(first9):
        t = (int(ch) + 9 - i) % 10
        if t:
            total += (t * 2 ** (9 - i)) % 9 or 9
    return (10 - total % 10) % 10


def tckn_check_digits(first9: str) -> str:
    """The TCKN's 10th and 11th digits from its first nine (guide, Annex C.2): the 10th is
    (7 x the sum of digits 1, 3, 5, 7, 9 - the sum of digits 2, 4, 6, 8) mod 10, the 11th the sum
    of the first ten digits mod 10."""
    d = [int(ch) for ch in first9]
    tenth = (sum(d[0:9:2]) * 7 - sum(d[1:8:2])) % 10
    eleventh = (sum(d) + tenth) % 10
    return f"{tenth}{eleventh}"


def validate_vkn(raw: str) -> Result[str]:
    """Vergi Kimlik Numarasi (VKN): 10 digits, the last a check digit (unofficial algorithm)."""
    return check_tax_id(
        raw,
        name="VKN",
        hint="10 digits",
        pattern=VKN_RE,
        checksum=lambda v: vkn_check_digit(v[:9]) == int(v[9]),
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


def validate_tckn(raw: str) -> Result[str]:
    """T.C. Kimlik No: 11 digits, the first never 0, the last two check digits (unofficial)."""
    return check_tax_id(
        raw,
        name="TCKN",
        hint="11 digits, not starting with 0",
        pattern=TCKN_RE,
        checksum=lambda v: tckn_check_digits(v[:9]) == v[9:],
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


def validate_mersis(raw: str) -> Result[str]:
    """MERSIS number: the 16-digit number MERSIS gives a registered company or business (Ministry
    of Trade). No public check digit."""
    return check_tax_id(raw, name="MERSIS number", hint="16 digits", pattern=MERSIS_RE)


# TODO(verify): the MERSIS number's 16 digits come from the Ministry of Trade's FAQ, not the
# Ticaret Sicili Yönetmeliği itself; whether it must be printed on trade documents isn't sourced.
REGISTRATIONS: Final = (
    RegistrationType("MERSIS", "MERSIS number", validate_mersis, hint="16 digits"),
)

# TODO(verify): legal review. VUK art. 253 keeps books and documents 5 years and TTK art. 82(5)
# keeps books, letters and vouchers 10 years; 10 years covers both for trade documents. Both run
# from the end of the record's calendar year (TTK art. 82(6)): an invoice of 15 March 2026 is kept
# to 31 December 2036. `RecordRetention.retain_until` counts whole years from the issue date and
# no core code evaluates `StartEvent` yet, so 10 years would release it on 15 March 2036, up to a
# year early. 11 years from the issue date always reaches 31 December of year + 10 (it keeps a
# document at most one year longer than the law asks). Go back to 10 when the core counts from
# the end of the calendar year (ADR 0068).
_RECORD_RETENTION: Final = RecordRetention(
    years=11,
    document_types=TRADE_RECORD_TYPES,
    basis=(
        "Invoices, customs, transport and payment documents: 10 years from the end of the year "
        "they were issued (Turkish Commercial Code art. 82(5)-(6); the Tax Procedure Law's "
        "5 years fall within it), so they are kept 11 years from their date."
    ),
    sources=(TTK_6102, VUK_213),
)

PACK = CountryPack(
    code="TR",
    name="Türkiye",
    default_currency="TRY",
    fiscal_year_start_month=1,
    # TODO(verify): GTİP is 12 digits for imports and exports (Ministry of Trade tariff schedule).
    tariff=TariffSchedule(
        name="Türk Gümrük Tarife Cetveli (GTİP)", import_digits=(12,), export_digits=(12,)
    ),
    tax_ids=(
        TaxIdType(
            "VKN",
            "Vergi Kimlik Numaras\u0131 (VKN)",
            validate_vkn,
            TaxIdHolder.BUSINESS,
            ChecksumStatus.UNOFFICIAL,
            "10 digits",
        ),
        TaxIdType(
            "TCKN",
            "T.C. Kimlik No (TCKN)",
            validate_tckn,
            TaxIdHolder.INDIVIDUAL,
            ChecksumStatus.UNOFFICIAL,
            "11 digits, not starting with 0",
            on_trade_documents=False,
        ),
    ),
    registrations=REGISTRATIONS,
    notes=(
        "The accounting period is normally the calendar year; the Ministry may set a special "
        "12-month period on request (Tax Procedure Law art. 174).",
        "VKN and TCKN check digits follow an unpublished algorithm: a mismatch is a warning.",
    ),
    sources=(VUK_213, TTK_6102, NVI_TCKN, MERSIS_FAQ, CHECK_DIGIT_GUIDE),
    record_retention=_RECORD_RETENTION,
    retention=RETENTION,
    calendar=CALENDAR,
    residency=RESIDENCY,
    document_languages=DOCUMENT_LANGUAGES,
)
