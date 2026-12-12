"""Proof-of-export evidence tasks (#69): the pure parts. When the evidence period starts for
each `StartEvent`, the due date (months, calendar days, working days on the seller's calendar),
the task's text, and whether the shipment holds every required document. Synthetic facts only."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest

from app.core.constants import TradeDirection
from app.core.shipment_constants import RequiredDocStatus
from app.models.customs import CustomsDeclaration
from app.models.shipment_execution import TransportDocument
from app.models.shipment_requirement import ShipmentDocRequirement
from app.packs.facts import (
    DayCount,
    Deadline,
    Destination,
    EvidenceRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    to_verify,
    verified,
)
from app.repositories import event_hooks
from app.repositories.shipment_requirement import DocumentFact
from app.services.calendars.business_days import CountryCalendar
from app.services.invoice_tax import evidence as ev
from app.services.invoice_tax.evidence import (
    EvidencePlan,
    ShipmentDates,
    all_on_file,
    dedupe_key,
    due_at,
    evidence_due,
    on_file,
    shipment_dates,
    start_on,
    task_detail,
    task_title,
    verify_note,
    waits_for_customs,
)

SOURCE = "https://example.test/synthetic-vat-notice"
ISSUE = date(2026, 12, 10)  # a Thursday
EXITED = date(2026, 12, 20)
BL = date(2026, 12, 18)
CLEARED = date(2026, 12, 15)
DECLARED = date(2026, 12, 12)
ALL_DATES = ShipmentDates(
    issue_date=ISSUE, exited_on=EXITED, bl_date=BL, cleared_on=CLEARED, declared_on=DECLARED
)
NO_CUSTOMS = ShipmentDates(issue_date=ISSUE)
# Sat-Sun weekend, 14 Dec 2026 (a Monday) a holiday, no package holidays.
CALENDAR = CountryCalendar(
    country="ZZ",
    weekend=frozenset({5, 6}),
    holiday_country=None,
    holiday_subdivision=None,
    calendar_known=True,
    extra_holidays=frozenset({date(2026, 12, 14)}),
)


def rule(
    start: StartEvent = StartEvent.INVOICE_DATE,
    *,
    months: int | None = 3,
    days: int | None = None,
    day_count: DayCount = DayCount.CALENDAR,
    documents: tuple[str, ...] = ("CUSTOMS_DEC", "BL"),
    consequence: str | None = "Charge VAT at the standard rate.",
    checked: bool = True,
    deadline: bool = True,
) -> EvidenceRule:
    return EvidenceRule(
        documents=documents,
        deadline=Deadline(
            start=start, months=months, days=days, day_count=day_count, rule="Within the period"
        )
        if deadline
        else None,
        consequence=consequence,
        provenance=verified(SOURCE) if checked else to_verify(SOURCE, what="Check the period"),
    )


def treatment(evidence: EvidenceRule | None, *, checked: bool = True) -> TaxTreatment:
    return TaxTreatment(
        code="SYN_ZERO_RATED",
        name="Synthetic export, zero-rated",
        applies_when="Goods leave the country",
        legal_basis="Synthetic VAT Act s.1",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        evidence=evidence,
        provenance=verified(SOURCE)
        if checked
        else to_verify(SOURCE, what="Confirm the treatment's deadline"),
    )


def plan(
    evidence: EvidenceRule,
    *,
    due: date | None = None,
    pending: bool = False,
    note: str | None = None,
) -> EvidencePlan:
    return EvidencePlan(
        treatment=treatment(evidence), evidence=evidence, verify_note=note, due=due, pending=pending
    )


# ---------------------------------------------------------------- when the period starts


@pytest.mark.parametrize(
    "start",
    [
        StartEvent.ISSUE,
        StartEvent.INVOICE_DATE,
        StartEvent.TIME_OF_SUPPLY,
        StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT,
    ],
)
def test_invoice_starts_count_from_the_issue_date(start: StartEvent) -> None:
    assert start_on(start, ALL_DATES) == ISSUE
    assert start_on(start, NO_CUSTOMS) == ISSUE


def test_export_counts_from_the_exit_else_the_bl_date() -> None:
    assert start_on(StartEvent.EXPORT, ALL_DATES) == EXITED
    assert start_on(StartEvent.EXPORT, ShipmentDates(issue_date=ISSUE, bl_date=BL)) == BL
    assert start_on(StartEvent.EXPORT, NO_CUSTOMS) is None


def test_clearance_and_acceptance_count_from_their_customs_dates() -> None:
    assert start_on(StartEvent.CUSTOMS_CLEARANCE, ALL_DATES) == CLEARED
    assert start_on(StartEvent.CUSTOMS_CLEARANCE, NO_CUSTOMS) is None
    assert start_on(StartEvent.DECLARATION_ACCEPTANCE, ALL_DATES) == DECLARED
    assert start_on(StartEvent.DECLARATION_ACCEPTANCE, NO_CUSTOMS) is None


@pytest.mark.parametrize(
    "start", [StartEvent.END_OF_CALENDAR_YEAR, StartEvent.FILING_DEADLINE, StartEvent.IMPORT_ENTRY]
)
def test_other_starts_give_no_date(start: StartEvent) -> None:
    assert start_on(start, ALL_DATES) is None


def test_earlier_of_invoice_or_payment_counts_from_an_advance_received_first() -> None:
    start = StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT
    advance = date(2026, 11, 20)
    assert start_on(start, ShipmentDates(issue_date=ISSUE, paid_on=advance)) == advance
    # A payment after the invoice changes nothing.
    assert start_on(start, ShipmentDates(issue_date=ISSUE, paid_on=date(2026, 12, 30))) == ISSUE
    za_style = rule(start, months=None, days=90)
    assert evidence_due(za_style, ShipmentDates(issue_date=ISSUE, paid_on=advance), CALENDAR) == (
        date(2027, 2, 18)
    )
    assert shipment_dates(ISSUE, [], [], paid_on=advance).paid_on == advance


# ---------------------------------------------------------------- due dates


def test_ac1_three_months_from_the_invoice_date() -> None:
    assert evidence_due(rule(), NO_CUSTOMS, CALENDAR) == date(2027, 3, 10)


def test_months_clamp_to_the_month_end() -> None:
    dates = ShipmentDates(issue_date=date(2026, 11, 30))
    assert evidence_due(rule(), dates, CALENDAR) == date(2027, 2, 28)


def test_calendar_days() -> None:
    assert evidence_due(rule(months=None, days=60), NO_CUSTOMS, CALENDAR) == date(2027, 2, 8)


def test_ac2_working_days_skip_the_weekend_and_holidays() -> None:
    # Thu 10 Dec + 3 working days: Fri 11, (Sat, Sun, holiday Mon 14), Tue 15, Wed 16.
    working = rule(months=None, days=3, day_count=DayCount.WORKING)
    assert evidence_due(working, NO_CUSTOMS, CALENDAR) == date(2026, 12, 16)
    calendar_days = rule(months=None, days=3)
    assert evidence_due(calendar_days, NO_CUSTOMS, CALENDAR) == date(2026, 12, 13)


def test_ac3_export_rule_waits_for_the_export_date() -> None:
    export = rule(StartEvent.EXPORT)
    assert evidence_due(export, NO_CUSTOMS, CALENDAR) is None
    assert waits_for_customs(export, NO_CUSTOMS) is True
    assert evidence_due(export, ALL_DATES, CALENDAR) == date(2027, 3, 20)
    assert waits_for_customs(export, ALL_DATES) is False


def test_a_rule_without_deadline_has_no_due_date_and_waits_for_nothing() -> None:
    open_ended = rule(deadline=False)
    assert evidence_due(open_ended, ALL_DATES, CALENDAR) is None
    assert waits_for_customs(open_ended, NO_CUSTOMS) is False


def test_an_invoice_start_never_waits() -> None:
    assert waits_for_customs(rule(), NO_CUSTOMS) is False
    assert waits_for_customs(rule(StartEvent.END_OF_CALENDAR_YEAR), NO_CUSTOMS) is False


def test_due_at_is_midnight_utc() -> None:
    assert due_at(date(2027, 3, 10)) == datetime(2027, 3, 10, tzinfo=UTC)
    assert due_at(None) is None


# ---------------------------------------------------------------- the task's text


def test_title_and_dedupe_key() -> None:
    assert task_title("INV-26-0042") == "Collect proof of export for INV-26-0042"
    invoice_id = uuid.uuid4()
    assert dedupe_key(invoice_id) == f"tax_evidence:{invoice_id}"


def test_detail_lists_the_documents_and_the_consequence() -> None:
    names = {"CUSTOMS_DEC": "Customs Declaration", "BL": "Bill of lading"}
    detail = task_detail(plan(rule(), due=date(2027, 3, 10)), names)
    assert detail == (
        "Needed: Customs Declaration (CUSTOMS_DEC), Bill of lading (BL). "
        "If missing: Charge VAT at the standard rate."
    )


def test_detail_falls_back_to_the_code_and_ends_the_consequence() -> None:
    evidence = rule(documents=("ZZ_PROOF",), consequence="Tax is due")
    detail = task_detail(plan(evidence, due=date(2027, 3, 10)), {})
    assert detail == "Needed: ZZ_PROOF. If missing: Tax is due."


def test_detail_without_consequence() -> None:
    detail = task_detail(plan(rule(consequence=None), due=date(2027, 3, 10)), {})
    assert "If missing" not in detail


def test_detail_says_why_there_is_no_due_date() -> None:
    waiting = task_detail(plan(rule(StartEvent.EXPORT), pending=True), {})
    assert "No due date yet: it is set when the export date is recorded (Within the period)" in (
        waiting
    )
    other = task_detail(plan(rule(StartEvent.END_OF_CALENDAR_YEAR)), {})
    assert "No due date: Within the period." in other
    assert "No due date" not in task_detail(plan(rule(deadline=False)), {})


def test_detail_says_an_earlier_payment_moves_the_deadline() -> None:
    za_style = rule(StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT, months=None, days=90)
    advance = date(2026, 11, 20)
    detail = task_detail(
        EvidencePlan(
            treatment=treatment(za_style),
            evidence=za_style,
            verify_note=None,
            due=date(2027, 2, 18),
            pending=False,
            starts=advance,
        ),
        {},
    )
    assert "Counted from 20 Nov 2026, the earlier of the invoice date and the first advance" in (
        detail
    )
    assert "A payment received before that date starts the period earlier" in detail
    # Other starts say nothing about payments.
    assert "Counted from" not in task_detail(plan(rule(), due=ISSUE), {})


def test_ac6_detail_carries_the_verify_note() -> None:
    detail = task_detail(plan(rule(), due=ISSUE, note="Check the period"), {})
    assert detail.endswith("Deadline to verify: Check the period")


# ---------------------------------------------------------------- to verify


def test_verify_note_from_the_evidence_rule() -> None:
    evidence = rule(checked=False)
    assert verify_note(treatment(evidence), evidence, None) == "Check the period"


def test_verify_note_from_the_treatment() -> None:
    evidence = rule()
    t = treatment(evidence, checked=False)
    assert verify_note(t, evidence, None) == "Confirm the treatment's deadline"


def test_the_snapshot_status_wins_over_the_pack() -> None:
    evidence = rule()
    t = treatment(evidence)
    assert verify_note(t, evidence, None) is None
    assert verify_note(t, evidence, "verified") is None
    note = verify_note(t, evidence, "to_verify")
    assert note is not None
    assert "still to be verified" in note
    assert verify_note(treatment(evidence, checked=False), evidence, "verified") is None


# ---------------------------------------------------------------- what's on file


def _doc(code: str, status: str) -> DocumentFact:
    return DocumentFact(uuid.uuid4(), code, status, datetime(2026, 12, 1, tzinfo=UTC))


def _req(code: str, status: RequiredDocStatus) -> ShipmentDocRequirement:
    return ShipmentDocRequirement(document_type_code=code, status=status.value)


def test_on_file_reads_documents_and_requirements() -> None:
    held = on_file(
        [
            _doc("BL", "in_review"),
            _doc("CI", "draft"),
            _doc("COO", "rejected"),
            _doc("PL", "requested"),
            _doc("INS", "not_started"),
            _doc("SDS", "not_required"),
        ],
        [
            _req("CUSTOMS_DEC", RequiredDocStatus.RECEIVED),
            _req("VGM", RequiredDocStatus.APPROVED),
            _req("AWB", RequiredDocStatus.MISSING),
            _req("DGD", RequiredDocStatus.WAIVED),
            _req("ECTN", RequiredDocStatus.IN_REVIEW),
        ],
    )
    assert held == {"BL", "CI", "CUSTOMS_DEC", "VGM"}


def test_a_discrepancy_document_is_not_on_file() -> None:
    # A bill of lading flagged with a discrepancy proves nothing yet, even while its requirement
    # row still says received; a second copy in hand of the same type does count.
    assert on_file([_doc("BL", "discrepancy")], []) == frozenset()
    assert on_file([_doc("BL", "discrepancy")], [_req("BL", RequiredDocStatus.RECEIVED)]) == (
        frozenset()
    )
    assert on_file([_doc("BL", "discrepancy"), _doc("BL", "approved")], []) == {"BL"}
    # Every status a document in hand can have counts; the others don't.
    for status in ("draft", "in_review", "approved", "issued", "submitted", "accepted"):
        assert on_file([_doc("BL", status)], []) == {"BL"}, status
    for status in ("not_started", "requested", "rejected", "not_required", "discrepancy"):
        assert on_file([_doc("BL", status)], []) == frozenset(), status


def test_all_on_file() -> None:
    held = frozenset({"BL", "CUSTOMS_DEC"})
    assert all_on_file(("CUSTOMS_DEC", "BL"), held)
    assert not all_on_file(("CUSTOMS_DEC", "BL", "COO"), held)
    assert not all_on_file((), held)


# ---------------------------------------------------------------- dates from the shipment


def _declaration(**kw: object) -> CustomsDeclaration:
    base: dict[str, object] = {
        "status": "completed",
        "trade_direction": TradeDirection.EXPORT.value,
        "exited_on": None,
        "cleared_on": None,
        "declaration_date": None,
    }
    return CustomsDeclaration(**{**base, **kw})


def _transport(status: str, **kw: object) -> TransportDocument:
    return TransportDocument(status=status, **{"on_board_date": None, "issue_date": None, **kw})


def test_shipment_dates_take_the_earliest_live_export_dates() -> None:
    dates = shipment_dates(
        ISSUE,
        [
            _declaration(exited_on=date(2026, 12, 22), cleared_on=date(2026, 12, 16)),
            _declaration(
                exited_on=EXITED, cleared_on=CLEARED, declaration_date=DECLARED, status="completed"
            ),
            _declaration(exited_on=date(2026, 12, 1), status="cancelled"),
            _declaration(exited_on=date(2026, 12, 2), trade_direction="import"),
        ],
        [
            _transport("issued", on_board_date=BL, issue_date=date(2026, 12, 19)),
            _transport("released", issue_date=date(2026, 12, 21)),
            _transport("draft", on_board_date=date(2026, 12, 3)),
            _transport("issued"),
        ],
    )
    assert dates == ALL_DATES


def test_shipment_dates_without_records() -> None:
    assert shipment_dates(ISSUE, [], []) == NO_CUSTOMS
    only_bl = shipment_dates(ISSUE, [], [_transport("issued", issue_date=BL)])
    assert only_bl.export_date == BL


# ---------------------------------------------------------------- hooks


def test_install_registers_one_hook_per_trigger() -> None:
    ev.install()
    ev.install()  # idempotent
    names = event_hooks.registered()
    assert {ev.HOOK_ISSUED, ev.HOOK_EXPORT, ev.HOOK_DOCUMENTS} <= names
    assert "invoice.issued" in ev.ISSUED_EVENTS
    assert "customs_declaration.event_recorded" in ev.EXPORT_EVENTS
    assert {"document.uploaded", "document.approved", "document.updated"} <= ev.DOCUMENT_EVENTS
    assert {"document.drafted", "document.revised"} <= ev.DOCUMENT_EVENTS
    assert ev.HOOK_SHIPMENT in names
    assert {
        "shipment.reference_recorded",
        "shipment.transport_document_recorded",
        "shipment.transport_document_issued",
    } <= ev.SHIPMENT_EVENTS
