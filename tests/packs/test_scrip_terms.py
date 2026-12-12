"""Scrip terms in packs (ADR 0377): `ScripTerms` validation and the default expiry, India's RoDTEP
and RoSCTL e-scrips (cited, honestly unverified, registered), and the scrip register's pure rules
(status from amounts and date, timer times). Hermetic."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.models.scrip import ScripMovementKind, ScripStatus, scrip_timer_key
from app.packs.base import IncentiveProgram, ProgrammeKind, ScripTerms
from app.packs.registry import get_pack, list_packs
from app.services.scrip_service import scrip_status, short_name, timer_due_at

SOURCE = "https://example.gov/escrip-regulations.pdf"
ROOT = Path(__file__).resolve().parents[2]


def terms(**kw: object) -> ScripTerms:
    values: dict[str, object] = {
        "validity_months": 24,
        "transferable": True,
        "sources": (SOURCE,),
        **kw,
    }
    return ScripTerms(**values)  # type: ignore[arg-type]


# ---------------------------------------------------------------- ScripTerms


@pytest.mark.parametrize(
    ("issued", "months", "expires"),
    [
        (date(2026, 11, 20), 24, date(2028, 11, 20)),
        (date(2028, 2, 29), 12, date(2029, 2, 28)),
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2026, 12, 31), 18, date(2028, 6, 30)),
    ],
)
def test_expiry_is_the_validity_after_creation(issued: date, months: int, expires: date) -> None:
    assert terms(validity_months=months).expires_on(issued) == expires


@pytest.mark.parametrize(
    "bad",
    [
        {"validity_months": 0},
        {"validity_months": 121},
        {"validity_from": "first_use"},
        {"sources": ()},
        {"sources": ("http://example.gov/x.pdf",)},
        {"verified": False},
    ],
)
def test_terms_are_validated(bad: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="scrip"):
        terms(**bad)


def test_unverified_terms_say_what_to_verify() -> None:
    t = terms(verified=False, verify="the validity period")
    assert (t.verified, t.verify, t.validity_from) == (False, "the validity period", "creation")


def test_a_programme_without_scrip_terms_by_default() -> None:
    p = IncentiveProgram("X_INCENTIVE", "X", kind=ProgrammeKind.INCENTIVE)
    assert p.scrip is None
    with_terms = IncentiveProgram(
        "X_INCENTIVE", "X", kind=ProgrammeKind.INCENTIVE, scrip=terms(transferable=False)
    )
    assert with_terms.scrip is not None
    assert with_terms.scrip.transferable is False


# ---------------------------------------------------------------- India


@pytest.mark.parametrize("code", ["RODTEP", "ROSCTL"])
def test_india_e_scrips_are_two_years_transferable_cited_and_unverified(code: str) -> None:
    program = get_pack("IN").incentive_program(code)
    assert program is not None
    scrip = program.scrip
    assert scrip is not None
    assert (scrip.validity_months, scrip.validity_from, scrip.transferable) == (
        24,
        "creation",
        True,
    )
    assert scrip.expires_on(date(2026, 11, 20)) == date(2028, 11, 20)
    # Read through a public notice and a Gazette copy, not the amending notification itself.
    assert scrip.verified is False
    assert scrip.verify is not None
    assert "79/2022" in scrip.verify
    assert any("bangalorecustoms.gov.in" in s for s in scrip.sources)
    assert any("Duty%20Credit%20Ledger" in s for s in scrip.sources)


def test_only_rodtep_and_rosctl_pay_in_scrips_and_the_programmes_stay_in_order() -> None:
    india = get_pack("IN")
    assert [p.code for p in india.incentive_programs if p.scrip is not None] == [
        "RODTEP",
        "ROSCTL",
    ]
    assert [p.code for p in india.incentive_programs] == [
        "RODTEP",
        "ROSCTL",
        "DRAWBACK",
        "ADVANCE_AUTHORISATION",
        "EPCG",
        "IGST_REFUND",
        "EOU_SEZ",
    ]
    rodtep = india.incentive_program("RODTEP")
    assert rodtep is not None
    # The rest of the programme is unchanged by the scrip terms.
    assert rodtep.verified is True
    assert "e-scrips are valid two years from creation." in rodtep.notes


def test_no_other_pack_claims_scrips_yet() -> None:
    for pack in list_packs():
        if pack.code == "IN":
            continue
        assert not [p.code for p in pack.incentive_programs if p.scrip is not None], pack.code


def test_the_india_scrip_note_is_registered_for_verification() -> None:
    register = (ROOT / "docs/reference/verify_register.yaml").read_text()
    assert "id: IN-ESCRIP-VALIDITY" in register
    programmes = (ROOT / "app/packs/in_/programmes.py").read_text()
    assert "TODO(verify): e-scrip validity and transfer" in programmes


# ---------------------------------------------------------------- the register's pure rules

FACE = Decimal("125000")
TODAY = date(2026, 12, 1)
EXPIRES = date(2028, 11, 20)


@pytest.mark.parametrize(
    ("balance", "last", "today", "status"),
    [
        (FACE, None, TODAY, ScripStatus.ACTIVE),
        (Decimal("75000"), ScripMovementKind.UTILISE, TODAY, ScripStatus.PARTLY_USED),
        (Decimal("75000"), ScripMovementKind.TRANSFER, TODAY, ScripStatus.PARTLY_USED),
        (Decimal(0), ScripMovementKind.UTILISE, TODAY, ScripStatus.USED),
        (Decimal(0), ScripMovementKind.TRANSFER, TODAY, ScripStatus.TRANSFERRED),
        (FACE, None, EXPIRES, ScripStatus.EXPIRED),
        (Decimal("1"), ScripMovementKind.UTILISE, date(2029, 1, 1), ScripStatus.EXPIRED),
        # Nothing left to lapse: a scrip used up before its expiry stays used.
        (Decimal(0), ScripMovementKind.UTILISE, date(2029, 1, 1), ScripStatus.USED),
        (Decimal(0), ScripMovementKind.TRANSFER, date(2029, 1, 1), ScripStatus.TRANSFERRED),
    ],
)
def test_status_follows_balance_last_movement_and_date(
    balance: Decimal, last: ScripMovementKind | None, today: date, status: ScripStatus
) -> None:
    assert (
        scrip_status(
            face_value=FACE, balance=balance, last_kind=last, expires_on=EXPIRES, today=today
        )
        is status
    )


def test_timers_fire_at_local_midnight_before_expiry() -> None:
    assert timer_due_at(EXPIRES, 60, UTC) == datetime(2028, 9, 21, tzinfo=UTC)
    assert timer_due_at(EXPIRES, 15, UTC) == datetime(2028, 11, 5, tzinfo=UTC)
    assert timer_due_at(EXPIRES, 0, UTC) == datetime(2028, 11, 20, tzinfo=UTC)
    # Midnight in the workspace's zone, as UTC: east of UTC the day before, west of it the
    # same day, later (so the scrip expires on the local expiry date, never a day early or late).
    kolkata, la = ZoneInfo("Asia/Kolkata"), ZoneInfo("America/Los_Angeles")
    assert timer_due_at(EXPIRES, 0, kolkata) == datetime(2028, 11, 19, 18, 30, tzinfo=UTC)
    assert timer_due_at(EXPIRES, 0, la) == datetime(2028, 11, 20, 8, tzinfo=UTC)
    assert timer_due_at(EXPIRES, 60, la) == datetime(2028, 9, 21, 7, tzinfo=UTC)  # PDT


def test_timer_keys_and_programme_short_names() -> None:
    sid = uuid.UUID("01900000-0000-7000-8000-000000000042")
    assert scrip_timer_key(sid, 60) == f"scrip:{sid}:expiry:60"
    india = get_pack("IN")
    rodtep = india.incentive_program("RODTEP")
    epcg = india.incentive_program("EPCG")
    assert rodtep is not None
    assert epcg is not None
    assert short_name(rodtep) == "RoDTEP"
    assert short_name(epcg) == "Export Promotion Capital Goods"
