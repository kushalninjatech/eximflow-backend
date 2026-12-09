"""The documentation desk's plan: rule codes over the snapshot's facts (pure, ADR 0456
"Documentation desk (#80)").

Every deadline comes from a record: a requirement's due date or the booking's documents cut-off,
the ETD, the LC's presentation period and expiry. An item without such a source has no deadline
(never a guess). The same items are the shipment's Next steps with every AI switch off.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from app.ai.desks.candidates import OpenItem
from app.ai.desks.documentation.snapshot import code_key
from app.ai.desks.snapshot import Snapshot
from app.core import copy
from app.validators.dates import presentation_deadline

# The forwarder sends the issued transport document within this long of the ETD.
BL_FINAL_GRACE = timedelta(days=2)

# Requirement codes that are certificates (origin, health, quality ...): their own rule code.
CERTIFICATE_CODES = frozenset(
    {
        "COO",
        "COO_PREF",
        "HEALTH",
        "PHYTO",
        "FUMIG",
        "COA",
        "INSP",
        "INS",
        "HALAL",
        "KOSHER_CERT",
        "GMP_CERT",
        "ISO_CERT",
        "ORGANIC_CERT",
        "ORGANIC_COI",
        "KC_CERT",
        "MILL_CERT",
        "CE_DOC",
    }
)

# Priorities: lower comes first.
PRIORITY = {
    "requirements_stale": 5,
    "bl_correction_pending": 20,
    "lc_presentation_window": 25,
    "required_doc_overdue": 30,
    "bl_draft_to_check": 35,
    "bl_draft_awaited": 40,
    "bl_final_awaited": 45,
    "coo_or_certificate_missing": 50,
    "required_doc_missing": 60,
    "consistency_finding_open": 70,
    "collections_handoff": 80,
}

DONE_STATUSES = frozenset({"closed", "cancelled"})
ISSUED = frozenset({"issued", "released"})


def _dt(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return None


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _list(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def day_start(day: date) -> datetime:
    """A date deadline as a time: the start of that day, UTC (the earlier reading is the safer)."""
    return datetime.combine(day, time(0, 0), UTC)


def document_name(code: str, snapshot: Snapshot | None = None) -> str:
    if code in copy.DOCUMENT_TYPES:
        return copy.DOCUMENT_TYPES[code]
    if snapshot is not None:
        name = _str(snapshot.value(f"req.{code_key(code)}.name"))
        if name:
            return name
    return code


def transport_name(snapshot: Snapshot) -> str:
    code = _str(snapshot.value("td.type")) or "BL"
    return copy.DOCUMENT_TYPES.get(code, copy.DESK_DOCUMENTATION["transport_document"])


def finding_text(snapshot: Snapshot, n: int) -> str:
    field = _str(snapshot.value(f"finding.{n}.field")) or ""
    label = copy.FIELD_LABELS.get(field, field.replace("_", " ").replace(".", " ") or "a value")
    reference = _str(snapshot.value(f"finding.{n}.reference"))
    if reference:
        source = copy.SOURCE_LABELS.get(reference, reference)
        return copy.DESK_DOCUMENTATION["finding"].format(field=label, source=source)
    return copy.DESK_DOCUMENTATION["finding_plain"].format(field=label)


def lc_number(snapshot: Snapshot) -> str:
    return _str(snapshot.value("lc.number")) or copy.DESK_DOCUMENTATION["no_lc_number"]


def is_done(snapshot: Snapshot) -> bool:
    return snapshot.value("shipment.status") in DONE_STATUSES


def lc_deadline(snapshot: Snapshot) -> datetime | None:
    """The presentation deadline: the period after the shipment date, capped by the LC's
    expiry (UCP 600 art. 14(c))."""
    shipped = snapshot.value("td.shipped_on")
    expiry = snapshot.value("lc.expiry")
    days = snapshot.value("lc.presentation_days")
    if not isinstance(shipped, date) or not isinstance(expiry, date) or not isinstance(days, int):
        return None
    return day_start(presentation_deadline(shipped, expiry, days))


def draft_findings(snapshot: Snapshot) -> list[int]:
    count = snapshot.value("finding.count")
    n = count if isinstance(count, int) else 0
    return [i for i in range(n) if snapshot.value(f"finding.{i}.on_draft") is True]


def bank_set_ready(snapshot: Snapshot) -> bool:
    """Every document the LC asks for has a final current document (an issued transport
    document counts)."""
    required = set(_list(snapshot.value("lc.required")))
    final = set(_list(snapshot.value("docs.final")))
    return bool(required) and required <= final and bool(_list(snapshot.value("lc.bank_set")))


def items_for(snapshot: Snapshot, now: datetime) -> list[OpenItem]:
    if not snapshot.facts or is_done(snapshot):
        return []
    items: list[OpenItem] = []
    names = copy.DESK_DOCUMENTATION_ITEMS

    def item(code: str, ref: str | None, title: str, facts: list[str], **kw: object) -> None:
        key = f"{code}:{ref}" if ref else code
        present = [f for f in facts if f in snapshot.facts]
        items.append(
            OpenItem.model_validate(
                {
                    "key": key[:80],
                    "title": title[:200],
                    "priority": PRIORITY[code],
                    "facts": tuple(present),
                    "provenance": snapshot.least_trusted(present),
                    **kw,
                }
            )
        )

    cutoff = _dt(snapshot.value("booking.doc_cutoff"))
    status = _str(snapshot.value("td.status"))

    # Required documents still missing (the rule-pack engine's checklist).
    if snapshot.value("req.total") == 0:
        item("requirements_stale", None, names["requirements_stale"], ["req.total"], deadline=now)
    for code in _list(snapshot.value("req.missing")):
        k = code_key(code)
        due = _dt(snapshot.value(f"req.{k}.due_at")) or cutoff
        facts = [f"req.{k}.name", f"req.{k}.due_at", f"req.{k}.provider", "booking.doc_cutoff"]
        name = document_name(code, snapshot)
        if code in CERTIFICATE_CODES:
            rule = "coo_or_certificate_missing"
        elif due is not None and due < now:
            rule = "required_doc_overdue"
        else:
            rule = "required_doc_missing"
        waiting = _str(snapshot.value(f"req.{k}.provider"))
        item(
            rule,
            k,
            names[rule].format(document=name),
            facts,
            deadline=due,
            waiting_on=waiting if waiting and waiting != "us" else "person",
        )

    # The transport document: draft awaited -> to check / correction -> final -> issued.
    doc = transport_name(snapshot)
    version = snapshot.value("td.version")
    v = version if isinstance(version, int) else 1
    td_facts = ["td.status", "td.version", "booking.doc_cutoff"]
    if snapshot.value("td.present") is not True:
        if snapshot.value("booking.status") == "confirmed":
            item(
                "bl_draft_awaited",
                None,
                names["bl_draft_awaited"].format(document=doc),
                ["booking.status", "booking.doc_cutoff"],
                deadline=cutoff,
                waiting_on="forwarder",
            )
    elif status == "draft":
        on_draft = draft_findings(snapshot)
        if on_draft:
            item(
                "bl_correction_pending",
                f"v{v}",
                names["bl_correction_pending"].format(
                    document=doc, version=v, finding=finding_text(snapshot, on_draft[0])
                ),
                [
                    *td_facts,
                    *(f"finding.{i}.{k}" for i in on_draft for k in ("field", "found")),
                ],
                deadline=cutoff,
                waiting_on="forwarder",
            )
        else:
            item(
                "bl_draft_to_check",
                f"v{v}",
                names["bl_draft_to_check"].format(document=doc, version=v),
                td_facts,
                deadline=cutoff,
                waiting_on="person",
            )
    elif status == "draft_approved":
        etd = _dt(snapshot.value("booking.etd")) or _dt(snapshot.value("shipment.etd"))
        item(
            "bl_final_awaited",
            None,
            names["bl_final_awaited"].format(document=doc),
            ["td.status", "booking.etd", "shipment.etd"],
            deadline=etd + BL_FINAL_GRACE if etd else None,
            waiting_on="forwarder",
        )

    # Document-check findings not about the draft (those are the correction above, and a draft a
    # person approved or the carrier issued supersedes them).
    count = snapshot.value("finding.count")
    for n in range(count if isinstance(count, int) else 0):
        if snapshot.value(f"finding.{n}.on_draft") is True:
            continue
        fid = _str(snapshot.value(f"finding.{n}.id"))
        if fid is None:
            continue
        item(
            "consistency_finding_open",
            fid,
            names["consistency_finding_open"].format(finding=finding_text(snapshot, n)),
            [f"finding.{n}.field", f"finding.{n}.reference", f"finding.{n}.found"],
            waiting_on="person",
        )

    issued = status in ISSUED
    # The LC presentation window, from the shipment date.
    if (
        snapshot.value("lc.present") is True
        and issued
        and snapshot.value("lc.presented") is not True
    ):
        item(
            "lc_presentation_window",
            None,
            names["lc_presentation_window"].format(lc=lc_number(snapshot)),
            ["lc.expiry", "lc.presentation_days", "td.shipped_on", "lc.presented"],
            deadline=lc_deadline(snapshot),
            waiting_on="person",
        )

    # The transport document is issued: payment follow-up is Collections' (ADR 0210 §4.3).
    if issued:
        invoices = snapshot.value("invoice.count")
        for n in range(invoices if isinstance(invoices, int) else 0):
            fid = _str(snapshot.value(f"invoice.{n}.id"))
            if fid is None or snapshot.value(f"invoice.{n}.handed") is True:
                continue
            ref = (
                _str(snapshot.value(f"invoice.{n}.ref"))
                or copy.DESK_DOCUMENTATION["no_invoice_number"]
            )
            item(
                "collections_handoff",
                fid,
                names["collections_handoff"].format(invoice=ref),
                [f"invoice.{n}.id", f"invoice.{n}.handed", "td.status"],
                waiting_on="person",
            )
    return items
