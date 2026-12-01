"""Normalisers the check operators compare with. Pure, total: bad input gives None, never raises.

Text normalisation folds case, accents and punctuation and canonicalises legal-form suffixes, so
"Busan Textile Co., Ltd." and "BUSAN TEXTILE CO LTD" compare equal while "... Corp." does not.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from app.core.text import ascii_fold
from app.validators.container import normalize_container_number
from app.validators.dg import normalize_hazard_class, normalize_un_number
from app.validators.hs import normalize_hs_code

# Multi-word forms first; values are the canonical token sequence.
_LEGAL_FORMS: tuple[tuple[str, str], ...] = (
    ("PRIVATE LIMITED", "PVT LTD"),
    ("PUBLIC LIMITED COMPANY", "PLC"),
    ("LIMITED LIABILITY COMPANY", "LLC"),
    ("LIMITED LIABILITY PARTNERSHIP", "LLP"),
    ("COMPANY LIMITED", "CO LTD"),
    ("PROPRIETARY LIMITED", "PTY LTD"),
    ("SOCIEDAD ANONIMA", "SA"),
    ("SOCIETE ANONYME", "SA"),
    ("AKTIENGESELLSCHAFT", "AG"),
    ("GESELLSCHAFT MIT BESCHRANKTER HAFTUNG", "GMBH"),
    ("SPOLKA Z OGRANICZONA ODPOWIEDZIALNOSCIA", "SP Z OO"),
)
_SINGLE_FORMS: dict[str, str] = {
    "LIMITED": "LTD",
    "LTD": "LTD",
    "PRIVATE": "PVT",
    "PVT": "PVT",
    "COMPANY": "CO",
    "CO": "CO",
    "CORPORATION": "CORP",
    "CORP": "CORP",
    "INCORPORATED": "INC",
    "INC": "INC",
    "PROPRIETARY": "PTY",
    "PTY": "PTY",
    "PTE": "PTE",
    "LLC": "LLC",
    "LLP": "LLP",
    "PLC": "PLC",
    "GMBH": "GMBH",
    "AG": "AG",
    "SA": "SA",
    "SAS": "SAS",
    "SARL": "SARL",
    "SPA": "SPA",
    "SRL": "SRL",
    "BV": "BV",
    "NV": "NV",
    "KG": "KG",
    "OY": "OY",
    "AB": "AB",
    "AS": "AS",
    "KK": "KK",
    "FZE": "FZE",
    "FZCO": "FZCO",
    "FZ": "FZ",
    "WLL": "WLL",
    "JSC": "JSC",
    "TBK": "TBK",
    "BHD": "BHD",
    "SDN": "SDN",
}
_CANONICAL_FORMS = frozenset(_SINGLE_FORMS.values())
# Dotted abbreviations collapse before punctuation is stripped: "S.A." -> "SA", "L.L.C." -> "LLC".
_DOTTED = re.compile(r"\b[A-Z](?:\.\s?[A-Z])+\b\.?")
_NON_ALNUM = re.compile(r"[^A-Z0-9]+")


def _collapse_dotted(text: str) -> str:
    return _DOTTED.sub(lambda m: re.sub(r"[.\s]", "", m.group(0)) + " ", text)


def normalize_text(value: str, *, drop_legal_form: bool = False) -> str:
    """Upper-case ASCII words, punctuation removed, '&' as AND, legal forms canonicalised.

    Long legal forms are canonicalised wherever they appear (the same mapping on both sides keeps
    comparisons symmetric). `drop_legal_form` removes the legal form ending each line.
    """
    lines = []
    for line in ascii_fold(value).upper().replace("&", " AND ").split("\n"):
        text = _NON_ALNUM.sub(" ", _collapse_dotted(line)).strip()
        padded = f" {text} "
        for long, short in _LEGAL_FORMS:
            padded = padded.replace(f" {long} ", f" {short} ")
        words = [_SINGLE_FORMS.get(w, w) for w in padded.split()]
        if drop_legal_form:
            while words and words[-1] in _CANONICAL_FORMS:
                words.pop()
        lines.extend(words)
    return " ".join(lines)


def tokens(value: str) -> list[str]:
    return normalize_text(value).split()


def upper_strip_space(value: str) -> str:
    return re.sub(r"\s+", "", value).upper()


def alnum_upper(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", ascii_fold(value)).upper()


def digits_only(value: str) -> str:
    return re.sub(r"\D", "", value)


_NUMBER = re.compile(r"[-+]?\d[\d,\s']*(?:\.\d+)?|[-+]?\.\d+")


def parse_decimal(value: object) -> Decimal | None:
    """12500, "12,500.00 KGS", "12 500,5"? -> only unambiguous forms; units and grouping ignored."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | Decimal):
        return Decimal(value)
    if not isinstance(value, str):
        return None
    m = _NUMBER.search(value.replace("\u00a0", " "))
    if m is None:
        return None
    raw = re.sub(r"[,\s']", "", m.group(0))
    try:
        number = Decimal(raw)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


_MONTHS = {
    m: i
    for i, names in enumerate(
        (
            ("JAN", "JANUARY"),
            ("FEB", "FEBRUARY"),
            ("MAR", "MARCH"),
            ("APR", "APRIL"),
            ("MAY",),
            ("JUN", "JUNE"),
            ("JUL", "JULY"),
            ("AUG", "AUGUST"),
            ("SEP", "SEPT", "SEPTEMBER"),
            ("OCT", "OCTOBER"),
            ("NOV", "NOVEMBER"),
            ("DEC", "DECEMBER"),
        ),
        start=1,
    )
    for m in names
}
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?$")
_DAY_MON_YEAR = re.compile(r"^(\d{1,2})[\s\-./]*([A-Z]{3,9})[\s\-./,]*(\d{4})$")
_MON_DAY_YEAR = re.compile(r"^([A-Z]{3,9})[\s\-./]*(\d{1,2})(?:ST|ND|RD|TH)?[\s,]+(\d{4})$")
_SWIFT = re.compile(r"^(\d{2})(\d{2})(\d{2})$")


def parse_date(value: object) -> date | None:
    """ISO dates, '12 NOV 2026', '12-Nov-2026', 'Nov 12, 2026' and SWIFT YYMMDD.

    All-numeric day/month forms ('12/11/2026') are refused: they are ambiguous across locales.
    """
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip().upper()
    try:
        if m := _ISO.match(text):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := _DAY_MON_YEAR.match(text):
            month = _MONTHS.get(m[2])
            return date(int(m[3]), month, int(m[1])) if month else None
        if m := _MON_DAY_YEAR.match(text):
            month = _MONTHS.get(m[1])
            return date(int(m[3]), month, int(m[2])) if month else None
        if m := _SWIFT.match(text):
            return date(2000 + int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None
    return None


def parse_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().upper()
        if text in {"TRUE", "YES", "Y", "CLEAN", "1"}:
            return True
        if text in {"FALSE", "NO", "N", "CLAUSED", "0"}:
            return False
    return None


def container_id(value: str) -> str:
    """'MSCU 123456-5' -> 'MSCU1234565' (ISO 6346 normalisation from app.validators)."""
    return normalize_container_number(value.strip())


def hs_code(value: str) -> str:
    """'5205.23.10' -> '52052310' (app.validators.hs)."""
    return normalize_hs_code(value.strip())


def un_number(value: str) -> str | None:
    """'UN 1090' / '1090' -> 'UN1090'; None when it isn't a UN number (app.validators.dg)."""
    return normalize_un_number(value).value


def hazard_class(value: str) -> str | None:
    """'Class 3' -> '3' (app.validators.dg)."""
    return normalize_hazard_class(value).value


def as_list(value: object) -> list[str] | None:
    """Lists stay lists; a comma/semicolon/newline separated string becomes one."""
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str):
        return [p for p in re.split(r"[,;\n]+", value) if p.strip()]
    return None
