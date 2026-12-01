"""Trade references in message text, by regex (deterministic linking, BUILD_PROMPT §8.1 step 4).

Found references are stored on the thread as candidates; the intake workflow matches them against
orders and shipments later. Container numbers are only accepted with a valid ISO 6346 check digit.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from app.core.integration_constants import ReferenceKind

MAX_REFERENCES = 50

# ISO 6346 letter values: A=10 upwards, skipping multiples of 11.
_LETTER_VALUES: dict[str, int] = {}
_value = 10
for _letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    if _value % 11 == 0:
        _value += 1
    _LETTER_VALUES[_letter] = _value
    _value += 1


def container_check_digit(owner_and_serial: str) -> int | None:
    """Check digit for the first 10 characters (4 letters + 6 digits), or None if malformed."""
    code = owner_and_serial.upper()
    if not re.fullmatch(r"[A-Z]{4}\d{6}", code):
        return None
    total = 0
    for i, ch in enumerate(code):
        value = _LETTER_VALUES[ch] if ch.isalpha() else int(ch)
        total += value * (2**i)
    return total % 11 % 10


def is_valid_container(number: str) -> bool:
    compact = re.sub(r"[\s-]", "", number).upper()
    if not re.fullmatch(r"[A-Z]{3}[UJZ]\d{7}", compact):
        return False
    return container_check_digit(compact[:10]) == int(compact[10])


@dataclass(frozen=True, slots=True)
class FoundReference:
    kind: ReferenceKind
    value: str
    source: str  # "subject" | "body"


_SEP = r"\s*(?:no\.?|nr\.?|num\.?|number|#|ref(?:erence)?\.?|id)?\s*[:#.\-]?\s*"
# A keyword must end at a word boundary ("BL" not in "BLUE"); "P.O." ends in a dot.
_END = r"(?![A-Za-z])"
_VALUE = r"([A-Z0-9][A-Z0-9/\-]{2,24})"

_CONTAINER = re.compile(r"\b([A-Z]{3}[UJZ])[\s-]?(\d{6})[\s-]?(\d)\b")
_CARRIER_BL = re.compile(
    r"\b((?:MAEU|MEDU|HLCU|CMDU|ONEY|COSU|EGLV|OOLU|ZIMU|YMLU|HDMU|SUDU|ANNU|APLU|WHLC|SMLM)"
    r"[A-Z0-9]{6,14})\b"
)
_KEYWORD_PATTERNS: tuple[tuple[ReferenceKind, re.Pattern[str]], ...] = (
    (
        ReferenceKind.BILL_OF_LADING,
        re.compile(
            r"\b(?:B/L|BL|BOL|MBL|HBL|bill\s+of\s+lading|connaissement|konnossement)" + _END + _SEP + _VALUE,
            re.IGNORECASE,
        ),
    ),
    (
        ReferenceKind.BOOKING,
        re.compile(r"\b(?:booking|bkg|bkng|buchung|reserva)" + _END + _SEP + _VALUE, re.IGNORECASE),
    ),
    (
        ReferenceKind.INVOICE,
        re.compile(
            r"\b(?:commercial\s+invoice|proforma\s+invoice|invoice|inv|factura|facture|rechnung)"
            + _END
            + _SEP
            + _VALUE,
            re.IGNORECASE,
        ),
    ),
    (
        ReferenceKind.PURCHASE_ORDER,
        re.compile(
            r"\b(?:purchase\s+order|P\.\s?O\.|PO(?!\s*box)|pedido|bestellung|commande)"
            + _END
            + r"(?!\s*\.?\s*box)"
            + _SEP
            + _VALUE,
            re.IGNORECASE,
        ),
    ),
)
# Our own numbering series (app/core/numbering.py): EXP-0418, RFQ-0231, QT-26-114, PI/26-27/088.
_SERIES = re.compile(r"\b(EXP|RFQ|QT|PI|SO|INV|PO)[-/]((?:\d{2}[-/](?:\d{2}[-/])?)?\d{3,6})\b")
_SERIES_KIND = {"INV": ReferenceKind.INVOICE, "PO": ReferenceKind.PURCHASE_ORDER}
# Words a keyword pattern may capture that are not references.
_STOPWORDS = frozenset({"DATE", "DATED", "ATTACHED", "COPY", "DRAFT", "NUMBER", "AMOUNT"})


def _clean(value: str) -> str:
    return value.upper().strip("-/. ")


def _iter_text(text: str, source: str) -> Iterator[FoundReference]:
    upper = text.upper()
    containers: set[str] = set()
    for m in _CONTAINER.finditer(upper):
        number = "".join(m.groups())
        if is_valid_container(number):
            containers.add(number)
            yield FoundReference(ReferenceKind.CONTAINER, number, source)
    for m in _SERIES.finditer(upper):
        prefix, rest = m.group(1), m.group(2)
        kind = _SERIES_KIND.get(prefix, ReferenceKind.INTERNAL)
        yield FoundReference(kind, f"{prefix}{m.group(0)[len(prefix)]}{rest}", source)
    for kind, pattern in _KEYWORD_PATTERNS:
        for m in pattern.finditer(text):
            value = _clean(m.group(1))
            if not any(c.isdigit() for c in value) or value in _STOPWORDS or value in containers:
                continue
            yield FoundReference(kind, value, source)
    for m in _CARRIER_BL.finditer(upper):
        value = m.group(1)
        if value not in containers and not is_valid_container(value):
            yield FoundReference(ReferenceKind.BILL_OF_LADING, value, source)


def extract_references(subject: str | None, body: str | None) -> list[FoundReference]:
    """Unique references in subject then body, in order of appearance, capped."""
    seen: set[tuple[ReferenceKind, str]] = set()
    found: list[FoundReference] = []
    for source, text in (("subject", subject or ""), ("body", body or "")):
        for ref in _iter_text(text, source):
            key = (ref.kind, ref.value)
            if key in seen:
                continue
            seen.add(key)
            found.append(ref)
            if len(found) >= MAX_REFERENCES:
                return found
    return found
