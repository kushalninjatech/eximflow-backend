"""Certificate status, reminder times and checklist coverage (ADR 0134). Pure."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest

from app.core.quality_constants import CertificateStatus
from app.services.quality.certificates import (
    CertificateFact,
    accepted_in,
    certificate_status,
    coverage,
    reminder_due,
    reminder_key,
    zone,
)

TODAY = date(2026, 12, 2)
T0 = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("valid_from", "valid_to", "status", "days"),
    [
        (None, None, CertificateStatus.ACTIVE, None),
        (None, date(2027, 6, 1), CertificateStatus.ACTIVE, 181),
        (None, date(2027, 1, 1), CertificateStatus.EXPIRING, 30),
        (None, date(2027, 1, 2), CertificateStatus.ACTIVE, 31),
        (None, TODAY, CertificateStatus.EXPIRING, 0),
        (None, date(2026, 12, 1), CertificateStatus.EXPIRED, -1),
        (date(2026, 12, 3), date(2027, 12, 3), CertificateStatus.NOT_YET_VALID, 366),
        (TODAY, None, CertificateStatus.ACTIVE, None),
    ],
)
def test_status_from_validity(
    valid_from: date | None, valid_to: date | None, status: CertificateStatus, days: int | None
) -> None:
    assert certificate_status(valid_from, valid_to, TODAY) == (status, days)


def test_reminders_fire_at_nine_in_the_workspace_zone() -> None:
    due = reminder_due(date(2027, 1, 15), 30, zone("Asia/Kolkata"))
    assert due == datetime(2026, 12, 16, 3, 30, tzinfo=UTC)
    assert reminder_due(date(2027, 1, 15), 0, zone("not/a-zone")) == datetime(
        2027, 1, 15, 9, 0, tzinfo=UTC
    )
    cid = uuid.UUID(int=7)
    assert reminder_key(cid, date(2027, 1, 15), 7) == (
        f"product_certificate.expiry:{cid}:2027-01-15:7"
    )


@pytest.mark.parametrize(
    ("markets", "country", "accepted"),
    [
        ((), "AE", True),
        (("AE",), "AE", True),
        (("GCC",), "SA", True),
        (("EU",), "DE", True),
        (("EU",), "US", False),
        (("MY", "ID"), "AE", False),
        (("AE",), None, False),
    ],
)
def test_markets(markets: tuple[str, ...], country: str | None, accepted: bool) -> None:
    assert accepted_in(markets, country) is accepted


def _cert(product: uuid.UUID, kind: str = "halal", **kw: object) -> CertificateFact:
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "product_id": product,
        "certificate_type": kind,
        "valid_from": None,
        "valid_to": date(2027, 6, 30),
        "markets": (),
        "document_id": uuid.uuid4(),
        "created_at": T0,
        **kw,
    }
    return CertificateFact(**values)  # type: ignore[arg-type]


def test_every_product_must_hold_a_valid_certificate() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    only_a = coverage([a, b], [_cert(a)], on=TODAY, destination="AE")
    assert only_a == []
    both = coverage([a, b, a], [_cert(a), _cert(b)], on=TODAY, destination="AE")
    assert [c.document_type_code for c in both] == ["HALAL"]


def test_expired_future_and_foreign_market_certificates_do_not_count() -> None:
    a = uuid.uuid4()
    for cert in (
        _cert(a, valid_to=date(2026, 12, 1)),
        _cert(a, valid_from=date(2026, 12, 3)),
        _cert(a, markets=("MY",)),
    ):
        assert coverage([a], [cert], on=TODAY, destination="AE") == []


def test_a_line_without_a_product_is_never_covered() -> None:
    a = uuid.uuid4()
    assert coverage([a, None], [_cert(a)], on=TODAY, destination="AE") == []
    assert coverage([], [_cert(a)], on=TODAY, destination="AE") == []


def test_sds_covers_both_codes_and_other_covers_nothing() -> None:
    a = uuid.uuid4()
    codes = [
        c.document_type_code
        for c in coverage([a], [_cert(a, "sds"), _cert(a, "other")], on=TODAY, destination="DE")
    ]
    assert codes == ["SDS", "MSDS"]


def test_the_first_expiry_is_reported_and_the_longest_per_product_counts() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    short = _cert(a, valid_to=date(2026, 12, 20))
    long_a = _cert(a, valid_to=date(2028, 1, 1))
    b_cert = _cert(b, valid_to=date(2027, 3, 1), created_at=datetime(2026, 11, 5, tzinfo=UTC))
    [covered] = coverage([a, b], [short, long_a, b_cert], on=TODAY, destination=None)
    assert covered.valid_to == date(2027, 3, 1)
    assert covered.document_id == b_cert.document_id
    assert set(covered.certificate_ids) == {long_a.id, b_cert.id}
    assert covered.created_at == datetime(2026, 11, 5, tzinfo=UTC)
