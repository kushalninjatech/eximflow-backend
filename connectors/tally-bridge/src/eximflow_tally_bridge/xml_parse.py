"""Reading Tally's answers (pure).

Import answers come in two documented shapes (help.tallysolutions.com "Sample XML", Aug 2025):

- `<RESPONSE><CREATED>1</CREATED><ALTERED>0</ALTERED>…<LASTVCHID>…</LASTVCHID>…</RESPONSE>`
  ("XML Response for Import Data Request");
- `<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>0</STATUS></HEADER><BODY><DATA><LINEERROR>…`
  `</LINEERROR><CREATED>0</CREATED>…<ERRORS>1</ERRORS>…</DATA></BODY></ENVELOPE>` (the
  "Voucher totals do not match!" example);

and Tally may answer `<EXCEPTION>…</EXCEPTION>` instead. The counters are read wherever they sit.
Responses are decoded from UTF-16 (BOM or NUL pattern) or UTF-8. A DOCTYPE or ENTITY declaration
is refused before parsing (no external entities, no entity expansion), and character references to
characters XML 1.0 forbids (Tally writes `&#4;` before reserved names) are dropped so the parser
accepts the document.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Final

from eximflow_tally_bridge.jobs import Op

COUNTERS: Final = (
    "created",
    "altered",
    "deleted",
    "combined",
    "ignored",
    "errors",
    "cancelled",
    "exceptions",
)
MAX_LINE_ERRORS: Final = 10
MAX_MESSAGE: Final = 300
MAX_NAMES: Final = 20_000

_DECLARATION = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)
_DTD = re.compile(r"<!(DOCTYPE|ENTITY)", re.IGNORECASE)
_CHAR_REF = re.compile(r"&#(x[0-9a-fA-F]+|[0-9]+);")
_RAW_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
# NUL padding, whitespace and a stray byte-order mark (U+FEFF) around an answer.
_PADDING = "\x00 \t\r\n" + chr(0xFEFF)


class TallyResponseError(ValueError):
    """Tally's answer can't be read (not XML, a refused construct, or nothing we recognise)."""


@dataclass(frozen=True)
class ImportResult:
    created: int = 0
    altered: int = 0
    deleted: int = 0
    combined: int = 0
    ignored: int = 0
    errors: int = 0
    cancelled: int = 0
    exceptions: int = 0
    last_vch_id: str | None = None
    last_mid: str | None = None
    line_errors: tuple[str, ...] = ()
    status: int | None = None
    exception: str | None = None

    def counters(self) -> dict[str, int]:
        return {name: int(getattr(self, name)) for name in COUNTERS}


@dataclass(frozen=True)
class Classified:
    """What an import answer means for one job item."""

    outcome: str  # created | altered | cancelled | rejected
    message: str | None = None
    tally_id: str | None = None
    line_errors: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class MasterName:
    name: str
    parent: str | None = None
    guid: str | None = None


# ---------------------------------------------------------------- decoding


def decode(raw: bytes, *, strip: bool = True) -> str:
    """Bytes from Tally to text: UTF-16 with a BOM or the NUL pattern of ASCII text, else UTF-8.
    Surrounding whitespace and NUL padding are removed unless `strip` is false."""
    if raw.startswith(b"\xff\xfe"):
        text = raw[2:].decode("utf-16-le", errors="replace")
    elif raw.startswith(b"\xfe\xff"):
        text = raw[2:].decode("utf-16-be", errors="replace")
    elif raw.startswith(b"\xef\xbb\xbf"):
        text = raw[3:].decode("utf-8", errors="replace")
    elif len(raw) >= 2 and raw[0] != 0 and raw[1] == 0:
        text = raw.decode("utf-16-le", errors="replace")
    elif len(raw) >= 2 and raw[0] == 0 and raw[1] != 0:
        text = raw.decode("utf-16-be", errors="replace")
    else:
        text = raw.decode("utf-8", errors="replace")
    return text.strip(_PADDING) if strip else text


def _drop_invalid_reference(match: re.Match[str]) -> str:
    ref = match.group(1)
    code = int(ref[1:], 16) if ref[0] in "xX" else int(ref)
    allowed = code in (0x9, 0xA, 0xD) or 0x20 <= code <= 0xD7FF or 0xE000 <= code <= 0xFFFD
    allowed = allowed or 0x10000 <= code <= 0x10FFFF
    return match.group(0) if allowed else ""


def _prepare(text: str) -> str:
    if _DTD.search(text):
        raise TallyResponseError("Tally's answer declares a DTD or entities; it was not read.")
    text = _DECLARATION.sub("", text, count=1)
    text = _CHAR_REF.sub(_drop_invalid_reference, text)
    return _RAW_CONTROL.sub("", text)


def _parse_tree(text: str) -> ET.Element | None:
    try:
        return ET.fromstring(text)  # noqa: S314 - DTDs/entities refused in `_prepare`
    except ET.ParseError:
        return None


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _int(text: str | None) -> int:
    try:
        return int(_clean(text) or 0)
    except ValueError:
        return 0


# ---------------------------------------------------------------- import answers


def parse_import_response(raw: bytes) -> ImportResult:
    text = _prepare(decode(raw))
    if not text:
        raise TallyResponseError("Tally sent an empty answer.")
    root = _parse_tree(text)
    result = _from_tree(root) if root is not None else _from_text(text)
    if result is None:
        raise TallyResponseError("Tally's answer was not an import result.")
    return result


def _from_tree(root: ET.Element) -> ImportResult | None:
    elements = list(root.iter())
    by_tag: dict[str, list[ET.Element]] = {}
    for element in elements:
        by_tag.setdefault(element.tag.upper(), []).append(element)
    found = any(name.upper() in by_tag for name in COUNTERS)
    line_errors = _trim(e.text for e in by_tag.get("LINEERROR", []))
    exception_texts = [_clean(e.text) for e in by_tag.get("EXCEPTION", [])]
    exception = next((t for t in exception_texts if t), None)
    status_elements = by_tag.get("STATUS", [])
    status = _int(status_elements[0].text) if status_elements else None
    if not (found or line_errors or exception or exception_texts or status is not None):
        return None

    def first(tag: str) -> str | None:
        values = by_tag.get(tag, [])
        return _clean(values[0].text) or None if values else None

    counters = {name: _int(first(name.upper())) for name in COUNTERS}
    if exception_texts and counters["exceptions"] == 0:
        counters["exceptions"] = 1
    return ImportResult(
        **counters,
        last_vch_id=_id(first("LASTVCHID")),
        last_mid=_id(first("LASTMID")),
        line_errors=line_errors,
        status=status,
        exception=exception[:MAX_MESSAGE] if exception else None,
    )


def _from_text(text: str) -> ImportResult | None:
    """Fallback for answers that aren't well-formed XML: read the tags we know."""

    def tag(name: str) -> list[str]:
        return re.findall(rf"<{name}\b[^>]*>(.*?)</{name}>", text, re.IGNORECASE | re.DOTALL)

    counters = {name: _int((tag(name.upper()) or ["0"])[0]) for name in COUNTERS}
    line_errors = _trim(tag("LINEERROR"))
    exception_texts = [_clean(t) for t in tag("EXCEPTION")]
    status_values = tag("STATUS")
    found = any(tag(name.upper()) for name in COUNTERS)
    if not (found or line_errors or exception_texts or status_values):
        return None
    if exception_texts and counters["exceptions"] == 0:
        counters["exceptions"] = 1
    exception = next((t for t in exception_texts if t), None)
    return ImportResult(
        **counters,
        last_vch_id=_id(_clean((tag("LASTVCHID") or [""])[0])),
        last_mid=_id(_clean((tag("LASTMID") or [""])[0])),
        line_errors=line_errors,
        status=_int(status_values[0]) if status_values else None,
        exception=exception[:MAX_MESSAGE] if exception else None,
    )


def _id(value: str | None) -> str | None:
    """Tally's master ids; "0" means none."""
    if not value or value.strip("0 ") == "":
        return None
    return value[:64]


def _trim(texts: Iterable[str | None]) -> tuple[str, ...]:
    out: list[str] = []
    for text in texts:
        cleaned = _clean(text)
        if cleaned and cleaned not in out:
            out.append(cleaned[:MAX_MESSAGE])
        if len(out) >= MAX_LINE_ERRORS:
            break
    return tuple(out)


def classify(result: ImportResult, op: str) -> Classified:
    """Rejected when Tally reports any error, exception, line error or failure status, or when
    nothing happened for this operation; else what it did."""
    problem: str | None = None
    if result.line_errors:
        problem = result.line_errors[0]
    elif result.exception:
        problem = result.exception
    elif result.errors or result.exceptions:
        problem = (
            f"Tally reported {result.errors or result.exceptions} error(s) and gave no detail."
        )
    elif result.status == 0:
        problem = "Tally refused the request."
    if problem is not None:
        return Classified("rejected", message=problem[:MAX_MESSAGE], line_errors=result.line_errors)
    tally_id = result.last_vch_id or result.last_mid
    if op == Op.VOUCHER_CANCEL:
        if result.cancelled or result.altered:
            return Classified("cancelled", tally_id=tally_id)
    elif result.created:
        return Classified("created", tally_id=tally_id)
    elif result.altered or result.combined:
        return Classified("altered", tally_id=tally_id)
    ignored = f" (ignored: {result.ignored})" if result.ignored else ""
    return Classified("rejected", message=f"Tally did not record it{ignored}.")


# ---------------------------------------------------------------- collection exports


def parse_collection(raw: bytes) -> list[MasterName]:
    """Names (and parents) from a collection export. Objects are the elements under COLLECTION
    that carry a NAME attribute or a NAME child; anything else is ignored. Names are trimmed,
    de-duplicated and capped at 20,000."""
    text = _prepare(decode(raw))
    if not text:
        raise TallyResponseError("Tally sent an empty answer.")
    root = _parse_tree(text)
    if root is None:
        raise TallyResponseError("Tally's answer was not readable XML.")
    exceptions = [_clean(e.text) for e in root.iter() if e.tag.upper() == "EXCEPTION"]
    if exceptions:
        raise TallyResponseError(f"Tally refused the export: {exceptions[0][:MAX_MESSAGE]}")
    status = next((e for e in root.iter() if e.tag.upper() == "STATUS"), None)
    if status is not None and _int(status.text) == 0 and not _collections(root):
        raise TallyResponseError("Tally refused the export.")
    containers = _collections(root) or [root]
    names: list[MasterName] = []
    seen: set[str] = set()
    for container in containers:
        for element in container:
            name = _object_name(element)
            if not name or name in seen:
                continue
            seen.add(name)
            names.append(MasterName(name=name, parent=_parent(element), guid=_guid(element)))
            if len(names) >= MAX_NAMES:
                return names
    return names


def _collections(root: ET.Element) -> list[ET.Element]:
    return [e for e in root.iter() if e.tag.upper() == "COLLECTION"]


def _object_name(element: ET.Element) -> str | None:
    for key, value in element.attrib.items():
        if key.upper() == "NAME" and _clean(value):
            return _clean(value)[:200]
    for child in element:
        if child.tag.upper() == "NAME" and _clean(child.text):
            return _clean(child.text)[:200]
        if child.tag.upper() == "NAME.LIST":
            for name in child:
                if name.tag.upper() == "NAME" and _clean(name.text):
                    return _clean(name.text)[:200]
    return None


def _parent(element: ET.Element) -> str | None:
    for child in element:
        if child.tag.upper() == "PARENT":
            return _clean(child.text)[:200] or None
    return None


MAX_GUID = 64


def _guid(element: ET.Element) -> str | None:
    """Tally's GUID child, trimmed; empty or longer than 64 characters counts as absent."""
    for child in element:
        if child.tag.upper() == "GUID":
            value = _clean(child.text)
            return value if value and len(value) <= MAX_GUID else None
    return None
