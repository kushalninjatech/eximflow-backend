"""Read an LC (MT700) or amendment (MT707) from a PDF or scan into SWIFT text (LC-02, LC-05; #56).

AI path (Document reading switch; the route refuses with 409 while it is off or in shadow): the
upload is held in memory only (no `documents` row, nothing stored), its pages' text comes from the
PDF text layer, scans through OCR. A quarantined reader (ADR 0016, no tools) returns SWIFT tags,
each with the text it was read from. Code does the rest: a tag whose quote is not on its page is
dropped, tags are put in canonical order, tags the parser would refuse or read at under 0.8
confidence are listed as unsure, and the MT700/MT707 parser says whether the text parses. The
overall confidence is the lowest tag confidence, never a model rating. Nothing is created: the
person reviews the text, then creates or amends the LC the usual way.

Manual twin: paste the SWIFT text or type the fields.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable

from app.ai.readers.base import ReaderInput, UntrustedText
from app.ai.readers.lc_swift import LcSwiftReader
from app.ai.schemas.swift_text import SwiftTag
from app.clients.ocr.base import OcrEngine, OcrError, OcrUnavailableError
from app.clients.rendering.base import DocumentRenderer, RenderError, RenderLimits
from app.clients.scanning.base import VirusScanner
from app.core import copy
from app.core.ai_usage import Meter, usage_key
from app.core.evidence import WordBox
from app.core.exceptions import (
    FileRejectedError,
    PayloadTooLargeError,
    UnprocessableError,
    UnsupportedMediaTypeError,
)
from app.core.files import safe_filename, sniff_mime
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.rules.lc.mt700 import (
    MT700ParseError,
    parse_mt700,
    parse_mt707,
    shipment_term,
    swift_amount,
    swift_date,
)
from app.schemas.lc_read import SwiftEvidence, SwiftKind, SwiftReadingRead
from app.services.ai_usage_service import UsageMeter

log = get_logger("lc.read")

WORKFLOW = "letters_of_credit"
MAX_BYTES = 10 * 2**20
MAX_PAGES = 10
MIN_CONFIDENCE = 0.8
LIMITS = RenderLimits(dpi=150, max_px=3000, max_pages=MAX_PAGES)

# MT700 sequence order (SWIFT category 7), then the MT707 fields. A tag of any option sorts at its
# number; tags this list doesn't know follow in tag order.
_ORDER_700 = [
    "27",
    "40A",
    "20",
    "23",
    "31C",
    "40E",
    "31D",
    "51",
    "50",
    "59",
    "32B",
    "39A",
    "39B",
    "39C",
    "41",
    "42C",
    "42",
    "42M",
    "42P",
    "43P",
    "43T",
    "44A",
    "44E",
    "44F",
    "44B",
    "44C",
    "44D",
    "45A",
    "46A",
    "47A",
    "71D",
    "71B",
    "48",
    "49",
    "58",
    "53",
    "78",
    "57",
    "72Z",
    "72",
]
_ORDER_707 = [
    "27",
    "20",
    "21",
    "23",
    "26E",
    "30",
    "31C",
    "31E",
    "31D",
    "22A",
    "52",
    "50B",
    "50",
    "59",
    "32B",
    "33B",
    "34B",
    "39A",
    "39B",
    "39C",
    "41",
    "42C",
    "42",
    "43P",
    "43T",
    "44A",
    "44E",
    "44F",
    "44B",
    "44C",
    "44D",
    "79",
    "72Z",
    "72",
]
_TAG_AT_LINE_START = re.compile(r"^\s*:\d{2}[A-Z]?:", re.MULTILINE)
_AMOUNT = re.compile(r"^[A-Z]{3}\d[\d,.]*$")
_TOLERANCE = re.compile(r"^\d{1,2}\s*/\s*\d{1,2}$")
_SPACE = re.compile(r"\s+")
_NON_DIGIT = re.compile(r"\D")
# A quote shorter than this ("5", "EUR") is on almost any page and proves nothing.
MIN_QUOTE_CHARS = 6
# Tags whose digits (and, for amounts, currency) must be visible in their quote.
_DIGIT_TAGS = ("30", "31C", "31D", "31E", "44C", "32B", "33B", "34B", "39A")
_AMOUNT_TAGS = ("32B", "33B", "34B")


def _norm(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


def _value_in_quote(tag: str, value: str, quote: str) -> bool:
    """True when a date, amount or tolerance value is what its quote prints (AC6).

    The value's digits must be in the quote's digits, and an amount's currency in the quote, so a
    value the document does not show cannot ride on an unrelated quote.
    """
    if tag not in _DIGIT_TAGS:
        return True
    digits = _NON_DIGIT.sub("", value)
    if not digits:
        return True  # nothing to compare; `_problem` sends a non-number to `unsure`
    if digits not in _NON_DIGIT.sub("", quote):
        return False
    return tag not in _AMOUNT_TAGS or value.strip()[:3].upper() in quote.upper()


def _order_key(kind: SwiftKind) -> Callable[[str], tuple[int, str]]:
    order = _ORDER_700 if kind is SwiftKind.MT700 else _ORDER_707

    def key(tag: str) -> tuple[int, str]:
        for index, known in enumerate(order):
            if tag == known or (len(known) == 2 and tag[:2] == known and tag[2:].isalpha()):
                return (index, tag)
        return (len(order), tag)

    return key


def _problem(tag: str, value: str) -> bool:
    """True when the MT700/MT707 parser would refuse this tag's value."""
    flat = _SPACE.sub("", value)
    if tag in ("31C", "31D", "31E", "44C"):
        return swift_date(value) is None
    if tag in ("32B", "33B", "34B"):
        if not _AMOUNT.match(flat):
            return True
        return swift_amount(flat[3:]) is None
    if tag == "39A":
        return _TOLERANCE.match(value.strip()) is None
    if tag in ("43P", "43T"):
        return shipment_term(value) is None
    return False


def _lines(words: list[WordBox]) -> list[str]:
    lines: list[list[str]] = []
    current: int | None = None
    for w in words:
        if current is None or w.line != current:
            lines.append([])
            current = w.line
        lines[-1].append(w.text)
    return [" ".join(parts) for parts in lines]


class LcReadService:
    def __init__(
        self,
        ctx: TenantContext,
        reader: LcSwiftReader,
        renderer: DocumentRenderer,
        ocr: OcrEngine | None,
        scanner: VirusScanner,
        meter: UsageMeter,
        *,
        ocr_languages: str = "eng",
    ) -> None:
        self._ctx = ctx
        self._reader = reader
        self._renderer = renderer
        self._ocr = ocr
        self._scanner = scanner
        self._meter = meter
        self._languages = ocr_languages

    async def read(self, kind: SwiftKind, filename: str | None, data: bytes) -> SwiftReadingRead:
        mime = await self._accept(filename, data)
        pages, rendered = await self._page_texts(data, mime)
        if not pages:
            raise UnprocessableError(copy.LC_READ["no_text"], details={"code": "lc_read_no_text"})
        text = "\n\n".join(f"=== page {n} ===\n{body}" for n, body in sorted(pages.items()))
        result = await self._reader.read(
            self._ctx,
            ReaderInput([UntrustedText(text, "pdf")]),
            workflow=WORKFLOW,
            node="read_swift",
        )
        if not result.ok or result.output is None:
            raise UnprocessableError(
                copy.LC_READ["unreadable"],
                details={"code": "lc_read_unreadable", "status": result.status.value},
            )
        reading = self._assemble(
            kind, result.output.message_type, result.output.tags, pages, result.run.id
        )
        # The pages were read by the model either way: meter them before a refusal.
        await self._meter.record(
            Meter.DOCUMENT_PAGES_READ,
            rendered,
            usage_key(Meter.DOCUMENT_PAGES_READ, "lc_read", result.run.id),
            feature="document_reading",
            ai_run_ids=[result.run.id],
        )
        if reading is None:
            raise UnprocessableError(
                copy.LC_READ["unreadable"], details={"code": "lc_read_unreadable"}
            )
        return reading

    # ---------------------------------------------------------------- file

    async def _accept(self, filename: str | None, data: bytes) -> str:
        if not data:
            raise UnprocessableError(
                copy.DOCUMENTS["empty_file"], details={"code": "lc_read_unreadable"}
            )
        if len(data) > MAX_BYTES:
            raise PayloadTooLargeError(
                copy.DOCUMENTS["too_large"].format(limit_mb=MAX_BYTES // 2**20),
                context={"limit": MAX_BYTES},
            )
        mime = sniff_mime(data)
        if mime is None:
            raise UnsupportedMediaTypeError(copy.DOCUMENTS["unsupported_type"])
        name = safe_filename(filename, fallback="document")
        scan = await self._scanner.scan(data, name)
        if not scan.clean:
            log.warning("lc_read_blocked_by_scan", tenant_id=str(self._ctx.tenant_id))
            raise FileRejectedError(copy.DOCUMENTS["rejected"])
        return mime

    async def _page_texts(self, data: bytes, mime: str) -> tuple[dict[int, str], int]:
        """Page number -> its printed lines (pages with no text at all are left out), and the
        number of pages rendered."""
        pages: dict[int, str] = {}
        rendered = 0
        try:
            async for page in self._renderer.render_pages(data, mime, LIMITS):
                rendered += 1
                words = list(page.words)
                if not words and self._ocr is not None:
                    try:
                        ocr = await self._ocr.recognize(page.png, languages=self._languages)
                        words = ocr.word_boxes
                    except OcrUnavailableError:
                        self._ocr = None  # not again for every page
                    except OcrError:
                        pass
                if words:
                    pages[page.number] = "\n".join(_lines(words))
        except RenderError as exc:
            raise UnprocessableError(str(exc), details={"code": "lc_read_unreadable"}) from exc
        return pages, rendered

    # ---------------------------------------------------------------- tags -> text

    def _assemble(
        self,
        kind: SwiftKind,
        found_type: str,
        tags: list[SwiftTag],
        pages: dict[int, str],
        ai_run_id: uuid.UUID,
    ) -> SwiftReadingRead | None:
        norm_pages = {n: _norm(body) for n, body in pages.items()}
        kept: dict[str, SwiftTag] = {}
        unsure: set[str] = set()
        dropped = False
        for t in tags:
            body = norm_pages.get(t.page)
            quote = _norm(t.quote)
            if t.tag in kept or body is None or len(quote) < MIN_QUOTE_CHARS or quote not in body:
                # A repeated tag keeps its first reading; a tag whose quote is not verbatim on its
                # page (or too short to prove anything) is dropped and left to a person.
                unsure.add(t.tag)
                dropped = True
                continue
            value = t.value.replace("\r\n", "\n").replace("\r", "\n").strip()
            value = re.sub(rf"^:?{t.tag}:", "", value).strip()
            if (
                not value
                or _TAG_AT_LINE_START.search(value)
                or not _value_in_quote(t.tag, value, quote)
            ):
                unsure.add(t.tag)
                dropped = True
                continue
            kept[t.tag] = t.model_copy(update={"value": value})
            if t.confidence < MIN_CONFIDENCE or _problem(t.tag, value):
                unsure.add(t.tag)
        if not kept:
            return None
        key = _order_key(kind)
        ordered = sorted(kept, key=key)
        text = "\n".join(f":{tag}:{kept[tag].value}" for tag in ordered)
        notes = [f":{tag}:" for tag in sorted(unsure, key=key)]
        message_type = kind.value.upper()
        if found_type != message_type:
            notes.append(copy.LC_READ["unsure_message_type"].format(found=found_type))
        try:
            if kind is SwiftKind.MT700:
                parse_mt700(text)
            else:
                parse_mt707(text)
            parsed_ok = True
        except MT700ParseError:
            parsed_ok = False
        return SwiftReadingRead(
            text=text,
            message_type="MT700" if kind is SwiftKind.MT700 else "MT707",
            # The lowest confidence of every tag returned; a tag dropped counts as 0.
            confidence=0.0 if dropped else min(t.confidence for t in tags),
            unsure=notes,
            evidence=[
                SwiftEvidence(tag=tag, page=kept[tag].page, quote=kept[tag].quote)
                for tag in ordered
            ],
            parsed_ok=parsed_ok,
            ai_run_id=ai_run_id,
        )
