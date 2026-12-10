"""Tally XML masters into proposals, rules only (no AI); #684, ADR 0724.

One `party` per Sundry Debtors / Sundry Creditors ledger and one `product` per stock item; ledgers
under any other parent (banks, duties, sales accounts, capital...) are skipped and nothing else
in the file is read. The file is untrusted data: values are copied as text, never followed, and
the XML is parsed with `defusedxml` (no DTDs, no entities, no external references).

TODO(verify): the tag list follows TallyPrime's XML export and our own bridge fixtures
(`connectors/tally-bridge/tests/fixtures/expected/ledger_create.xml`); older Tally.ERP 9 exports
may name HSN under `GSTDETAILS.LIST` (handled).
"""

from __future__ import annotations

from typing import Final
from xml.etree.ElementTree import Element

from defusedxml.ElementTree import fromstring

from app.core.logging import get_logger
from app.core.onboarding_constants import FileReason, FileStatus, ProposalKind, ProposalSource
from app.services.onboarding.handlers import (
    EvidenceItem,
    FileFacts,
    FileHandler,
    FileJob,
    HandlerDeps,
    HandlerResult,
    RawProposal,
)

log = get_logger(__name__)

MAX_PROPOSALS: Final = 5_000
MAX_VALUE: Final = 500
SKU_MAX: Final = 40
ROLE_BY_PARENT: Final = {"Sundry Debtors": "customer", "Sundry Creditors": "supplier"}
ASSUMED_COUNTRY_CONFIDENCE: Final = 0.5


class TallyUnreadableError(Exception):
    """The file is not Tally masters XML we can read (broken, hostile or no `TALLYMESSAGE`)."""


def _text(element: Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    value = element.text.strip()
    return value[:MAX_VALUE] if value else None


def _first(parent: Element, path: str) -> str | None:
    for found in parent.findall(path):
        if (value := _text(found)) is not None:
            return value
    return None


def _last(parent: Element, path: str) -> str | None:
    values = [v for found in parent.findall(path) if (v := _text(found)) is not None]
    return values[-1] if values else None


def _attr(element: Element, name: str) -> str | None:
    value = (element.get(name) or "").strip()
    return value[:MAX_VALUE] if value else None


class _Builder:
    def __init__(self, kind: ProposalKind) -> None:
        self.kind = kind
        self.values: dict[str, str] = {}
        self.confidence: dict[str, float] = {}
        self.evidence: list[EvidenceItem] = []

    def put(self, key: str, value: str | None, quote: str | None = None) -> None:
        """A value the file states: confidence 1.0 and evidence quoting the raw text."""
        if value is None:
            return
        self.values[key] = value
        self.confidence[key] = 1.0
        self.evidence.append(EvidenceItem(field=key, quote=quote or value, page=None))

    def build(self) -> RawProposal:
        return RawProposal(
            kind=self.kind,
            source=ProposalSource.TALLY,
            values=self.values,
            evidence=tuple(self.evidence),
            field_confidence=self.confidence,
        )


def _party(ledger: Element, *, home_country: str) -> RawProposal | None:
    role = ROLE_BY_PARENT.get(_first(ledger, "PARENT") or "")
    if role is None:
        return None
    name = _attr(ledger, "NAME") or _first(ledger, "NAME.LIST/NAME")
    if name is None:
        return None
    b = _Builder(ProposalKind.PARTY)
    b.put("legal_name", name)
    mailing = _first(ledger, "MAILINGNAME.LIST/MAILINGNAME")
    if mailing is not None and mailing != name:
        b.put("display_name", mailing)
    b.put("roles", role, quote=_first(ledger, "PARENT"))
    lines = [v for a in ledger.findall("ADDRESS.LIST/ADDRESS") if (v := _text(a)) is not None]
    if lines:
        b.put("address_line1", lines[0])
    if len(lines) > 1:
        b.put("address_line2", ", ".join(lines[1:])[:MAX_VALUE])
    b.put("region", _first(ledger, "LEDSTATENAME"))
    b.put("postal_code", _first(ledger, "PINCODE"))
    country = _first(ledger, "COUNTRYNAME") or _first(ledger, "COUNTRYOFRESIDENCE")
    if country is not None:
        b.put("country", country)
    elif home_country:
        b.values["country"] = home_country
        b.confidence["country"] = ASSUMED_COUNTRY_CONFIDENCE
    b.put(
        "tax_id",
        _first(ledger, "PARTYGSTIN")
        or _first(ledger, "GSTIN")
        or _first(ledger, "INCOMETAXNUMBER"),
    )
    b.put("email", _first(ledger, "EMAIL"))
    b.put("phone", _first(ledger, "LEDGERPHONE") or _first(ledger, "LEDGERMOBILE"))
    b.put("contact_name", _first(ledger, "LEDGERCONTACT"))
    return b.build()


def _product(item: Element) -> RawProposal | None:
    name = _attr(item, "NAME") or _first(item, "NAME.LIST/NAME")
    if name is None:
        return None
    b = _Builder(ProposalKind.PRODUCT)
    b.put("name", name)
    b.put("sku", name.upper().replace(" ", "-")[:SKU_MAX], quote=name)
    b.put("unit", _first(item, "BASEUNITS"))
    b.put(
        "hs_code",
        _last(item, "HSNDETAILS.LIST/HSNCODE") or _last(item, "GSTDETAILS.LIST/HSNCODE"),
    )
    return b.build()


def parse_tally_masters(data: bytes, *, home_country: str) -> list[RawProposal]:
    """Proposals from a Tally masters export. Pure; raises `TallyUnreadableError` when the XML can't
    be parsed (DTDs and entities are refused unexpanded) or holds no `TALLYMESSAGE`."""
    try:
        root = fromstring(data, forbid_dtd=True)
    except Exception as exc:  # defusedxml/expat raise several types (LookupError for an unknown encoding) for bad or hostile XML
        raise TallyUnreadableError(type(exc).__name__) from exc
    messages = list(root.iter("TALLYMESSAGE"))  # includes the root when it is one
    if not messages:
        raise TallyUnreadableError("no_tallymessage")
    out: list[RawProposal] = []
    for message in messages:
        for child in message:
            proposal = (
                _party(child, home_country=home_country)
                if child.tag == "LEDGER"
                else _product(child)
                if child.tag == "STOCKITEM"
                else None
            )
            if proposal is None:
                continue
            if len(out) >= MAX_PROPOSALS:
                log.warning("tally_masters_cut", kept=MAX_PROPOSALS)
                return out
            out.append(proposal)
    return out


def build_tally_handler(deps: HandlerDeps) -> FileHandler:
    """Parses the export; `read` with the proposals, or `needs_manual`/`tally_unreadable`."""
    max_bytes = deps.settings.import_max_bytes

    async def handle(job: FileJob) -> HandlerResult:
        if len(job.data) > max_bytes:
            return HandlerResult(status=FileStatus.NEEDS_MANUAL, reason=FileReason.TALLY_UNREADABLE)
        try:
            proposals = parse_tally_masters(job.data, home_country=job.home_country)
        except TallyUnreadableError:
            return HandlerResult(status=FileStatus.NEEDS_MANUAL, reason=FileReason.TALLY_UNREADABLE)
        return HandlerResult(
            status=FileStatus.READ,
            proposals=tuple(proposals),
            facts=FileFacts(doc_type="tally_masters"),
        )

    return handle
