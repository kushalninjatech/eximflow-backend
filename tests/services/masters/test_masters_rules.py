"""Pure rules of masters-ext (ADRs 0130-0132): KYC status, credit limit state and the exposure
verdict, conversion to the base currency, and what a party merge discovers and combines."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.core.masters_constants import (
    CreditLimitSource,
    CreditLimitState,
    ExposureStatus,
    KycStatus,
    PartyKycStatus,
)
from app.models.credit import PartyCreditLimit
from app.models.party_bank import PartyBankAccount
from app.repositories.party_merge import party_references
from app.schemas.credit import ExposureAmount, ExposureLimit
from app.services.credit_service import CreditService, limit_state
from app.services.fx_convert import Converter
from app.services.party_kyc_service import kyc_reminder_key, kyc_status, party_kyc_status
from app.services.party_merge_service import _bank_key, _moves, _union
from app.services.payments.matching import FxRate

TODAY = date(2026, 12, 2)


@pytest.mark.parametrize(
    ("expires_on", "status", "days"),
    [
        (None, KycStatus.VALID, None),
        (date(2027, 6, 1), KycStatus.VALID, 181),
        (date(2027, 1, 1), KycStatus.EXPIRING, 30),
        (date(2027, 1, 2), KycStatus.VALID, 31),
        (TODAY, KycStatus.EXPIRING, 0),
        (date(2026, 12, 1), KycStatus.EXPIRED, -1),
    ],
)
def test_kyc_status_on_a_day(expires_on: date | None, status: KycStatus, days: int | None) -> None:
    assert kyc_status(expires_on, TODAY) == (status, days)


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([], PartyKycStatus.NONE),
        ([KycStatus.VALID], PartyKycStatus.VALID),
        ([KycStatus.VALID, KycStatus.EXPIRING], PartyKycStatus.EXPIRING),
        ([KycStatus.EXPIRED, KycStatus.EXPIRING, KycStatus.VALID], PartyKycStatus.EXPIRED),
    ],
)
def test_the_partys_kyc_status_is_its_worst_file(
    statuses: list[KycStatus], expected: PartyKycStatus
) -> None:
    assert party_kyc_status(statuses) is expected


def test_kyc_reminder_keys_change_with_the_date() -> None:
    doc = uuid.uuid4()
    assert kyc_reminder_key(doc, date(2027, 1, 1), 7) != kyc_reminder_key(doc, date(2027, 2, 1), 7)
    assert kyc_reminder_key(doc, date(2027, 1, 1), 7).startswith("party_kyc.expiry:")


def _limit(valid_from: date | None, valid_to: date | None) -> PartyCreditLimit:
    return PartyCreditLimit(
        source="internal",
        amount=Decimal(1),
        currency="USD",
        valid_from=valid_from,
        valid_to=valid_to,
    )


@pytest.mark.parametrize(
    ("valid_from", "valid_to", "state"),
    [
        (None, None, CreditLimitState.ACTIVE),
        (date(2027, 1, 1), None, CreditLimitState.UPCOMING),
        (None, date(2026, 12, 1), CreditLimitState.EXPIRED),
        (TODAY, TODAY, CreditLimitState.ACTIVE),
    ],
)
def test_limit_state(
    valid_from: date | None, valid_to: date | None, state: CreditLimitState
) -> None:
    assert limit_state(_limit(valid_from, valid_to), TODAY) is state


def _exposure_limit(base: str | None, ident: uuid.UUID | None = None) -> ExposureLimit:
    return ExposureLimit(
        id=ident or uuid.uuid4(),
        source=CreditLimitSource.INTERNAL,
        amount=Decimal(1),
        currency="USD",
        valid_to=None,
        base_amount=Decimal(base) if base is not None else None,
        headroom=None,
        utilisation_pct=None,
    )


def test_exposure_verdicts() -> None:
    status = CreditService._status
    assert status([], [], Decimal(5)) == (ExposureStatus.NO_LIMIT, None)
    small, big = _exposure_limit("100"), _exposure_limit("1000")
    verdict, binding = status([big, small], [], Decimal("100"))
    assert verdict is ExposureStatus.WITHIN_LIMIT
    assert binding is small
    assert status([big, small], [], Decimal("100.01"))[0] is ExposureStatus.OVER_LIMIT
    missing = ExposureAmount(currency="EUR", amount=Decimal(1), count=1)
    assert status([big], [missing], Decimal(0)) == (ExposureStatus.UNKNOWN, None)
    assert status([_exposure_limit(None)], [], Decimal(0)) == (ExposureStatus.UNKNOWN, None)


def test_conversion_uses_the_newest_rate_within_30_days_and_rounds_once() -> None:
    rates = [
        FxRate("USD", "INR", date(2026, 11, 1), Decimal("80.0")),
        FxRate("USD", "INR", date(2026, 11, 30), Decimal("83.3333")),
        FxRate("INR", "AED", date(2026, 12, 1), Decimal("0.0441")),
    ]
    converter = Converter(rates, "INR", TODAY)
    converted = converter.convert(Decimal("10.01"), "USD")
    assert converted is not None
    assert converted.amount == Decimal("834.17")
    assert converted.rate == Decimal("83.3333")
    # Inverse rates count; an unknown currency is None, never guessed.
    aed = converter.convert(Decimal("100"), "AED")
    assert aed is not None
    assert aed.amount > Decimal(2000)
    assert converter.convert(Decimal(1), "JPY") is None
    same = converter.convert(Decimal("1.005"), "INR")
    assert same is not None
    assert same.amount == Decimal("1.01")
    old = Converter([FxRate("USD", "INR", date(2026, 10, 1), Decimal(80))], "INR", TODAY)
    assert old.convert(Decimal(1), "USD") is None


def test_merge_discovers_every_party_reference_from_the_schema() -> None:
    refs = {(r.table, r.column, r.type_column) for r in party_references()}
    assert ("sales_orders", "customer_id", None) in refs
    assert ("shipments", "notify_party_id", None) in refs
    assert ("party_kyc_documents", "party_id", None) in refs
    assert ("legal_entities", "party_id", None) in refs
    assert ("comments", "subject_id", "subject_type") in refs
    assert ("tasks", "record_id", "record_type") in refs
    assert ("commitments", "party_id", None) in refs
    tables = {t for t, _, _ in refs}
    # History, side effects in flight, the redirect and the merge records are left alone.
    assert not tables & {"audit_log", "domain_events", "outbox", "timers", "party_merges"}
    assert ("parties", "merged_into_id", None) not in refs


def test_merge_helpers() -> None:
    assert _union(["a", "b"], ["b", "c"]) == ["a", "b", "c"]
    assert _union([{"type": "VAT", "value": "1"}], [{"type": "VAT", "value": "1"}]) == [
        {"type": "VAT", "value": "1"}
    ]
    account = PartyBankAccount(currency="EUR", iban="de89 3704 0044 0532 0130 00")
    assert _bank_key(account) == ("EUR", "DE89370400440532013000")
    assert _bank_key(PartyBankAccount(currency="EUR")) is None
    moves = _moves({"sales_orders.customer_id": 2, "contacts.party_id": 1, "x_table.party_id": 3})
    assert [(m.label, m.count) for m in moves] == [
        ("Contacts", 1),
        ("Sales orders", 2),
        ("X table", 3),
    ]


def test_every_notification_kind_has_a_label_and_a_text() -> None:
    from app.core import copy
    from app.core.record_constants import NotificationKind

    for kind in NotificationKind:
        assert kind.value in copy.NOTIFICATION_KIND_LABELS, kind
        assert kind.value in copy.NOTIFICATION_TEXT, kind
