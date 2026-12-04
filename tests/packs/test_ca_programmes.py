"""Canada: duty drawback, the Duties Relief Program and the EDC program with their sourced claim
windows, steps and records, and no export-proceeds regime (#140, ADR 0126).

Assertions say that the facts this ticket adds are present; later tickets may add more."""

from __future__ import annotations

import dataclasses
from datetime import date
from pathlib import Path

import pytest
from scripts.verify_report import load_register, unverified_data

from app.core.constants import TradeDirection
from app.packs.base import (
    ClaimDates,
    DeadlineAnchor,
    IncentiveFacts,
    IncentiveProgram,
    ProgrammeKind,
)
from app.packs.ca.programmes import (
    CT_S113,
    D7_4_1,
    D7_4_2,
    ETA_S273_1,
    SOR_96_42,
    SOR_96_44,
)
from app.packs.registry import get_pack
from app.services.incentive_service import _lapsed
from tests.packs.pack_contents import problems

CA = get_pack("CA")
ROOT = Path(__file__).resolve().parents[2]
REGISTER = ROOT / "docs" / "reference" / "verify_register.yaml"


def program(code: str) -> IncentiveProgram:
    found = CA.incentive_program(code)
    assert found is not None, code
    return found


def facts(declaration: dict[str, object], **kw: object) -> IncentiveFacts:
    base: dict[str, object] = {
        "programme": "DRAWBACK",
        "declaration_ref": "CERS-1",
        "declaration_date": date(2026, 12, 1),
        "declaration": declaration,
        "invoice_ref": None,
        "invoice_amount": None,
        "invoice_currency": None,
        "realised": False,
        "today": date(2026, 12, 4),
    }
    base.update(kw)
    return IncentiveFacts(**base)  # type: ignore[arg-type]


def register_anchors() -> dict[str, set[str]]:
    """Register entry id -> its data keys and path texts."""
    out: dict[str, set[str]] = {}
    for item in load_register(REGISTER).items:
        out[item.id] = {a.data or a.text or "" for a in item.anchors}
    return out


# ------------------------------------------------------------------ AC1


def test_ac1_drawback_window_and_lapse() -> None:
    drawback = program("DRAWBACK")
    assert drawback.kind is ProgrammeKind.DRAWBACK
    assert {CT_S113, D7_4_2, SOR_96_42} <= set(drawback.sources)
    assert not drawback.verified
    assert drawback.verify

    window = drawback.windows[0]
    assert window.anchor is DeadlineAnchor.IMPORT_DATE  # the release of the imported goods
    assert (window.months, window.days) == (48, 0)
    assert window.lapses
    assert not window.verified
    assert window.verify
    assert "s.113(3)(c)" in window.verify
    assert CT_S113 in window.sources
    assert D7_4_2 in window.sources

    # Goods released 2026-12-01 and exported: the claim is due by 2030-12-01.
    dates = ClaimDates(date(2027, 3, 1), facts={"import_date": "2026-12-01"})
    deadline = drawback.deadline("SAME_CONDITION", dates)
    assert deadline is not None
    assert deadline.on == date(2030, 12, 1)
    assert deadline.anchor_date == date(2026, 12, 1)
    assert deadline.window is window
    leap = drawback.deadline("PROCESSED", ClaimDates(None, facts={"import_date": "2024-02-29"}))
    assert leap is not None
    assert leap.on == date(2028, 2, 29)

    # Spirits, wine or beer have five years (SOR/96-42 s.10).
    spirits = drawback.deadline("SPIRITS_WINE_BEER", dates)
    assert spirits is not None
    assert spirits.on == date(2031, 12, 1)
    assert spirits.window.lapses
    assert not spirits.window.verified

    # No release date, no deadline (never a guessed one).
    assert drawback.deadline("SAME_CONDITION", ClaimDates(date(2027, 3, 1))) is None

    # The refund tracker's lapse blocker (incentive_service._lapsed): a claim past the window
    # lapses once the window is verified; while it is to verify the deadline shows, marked, and
    # the blocker stays off (ADR 0127).
    assert not _lapsed(deadline, date(2030, 12, 2))
    verified = dataclasses.replace(
        deadline, window=dataclasses.replace(window, verified=True, verify=None)
    )
    assert _lapsed(verified, date(2030, 12, 2))
    assert not _lapsed(verified, date(2030, 12, 1))


def test_ac1_drawback_lapse_is_off_while_unverified() -> None:
    deadline = program("DRAWBACK").deadline(
        "SAME_CONDITION", ClaimDates(None, facts={"import_date": "2020-01-15"})
    )
    assert deadline is not None
    assert deadline.on == date(2024, 1, 15)
    assert not deadline.window.verified
    assert not _lapsed(deadline, date(2026, 12, 4))


def test_ac1_lapse_blocker_fires_for_a_verified_window() -> None:
    drawback = program("DRAWBACK")
    window = dataclasses.replace(drawback.windows[0], verified=True, verify=None)
    checked = dataclasses.replace(drawback, windows=(window,))
    deadline = checked.deadline(
        "SAME_CONDITION", ClaimDates(None, facts={"import_date": "2020-01-15"})
    )
    assert deadline is not None
    assert _lapsed(deadline, date(2026, 12, 4))


def test_ac1_drawback_claim_types_and_blockers() -> None:
    drawback = program("DRAWBACK")
    codes = {t.code for t in drawback.claim_types}
    assert {"SAME_CONDITION", "PROCESSED", "EQUIVALENT", "SPIRITS_WINE_BEER"} <= codes
    assert all(t.basis for t in drawback.claim_types)

    def blockers(declaration: dict[str, object], **kw: object) -> list[str]:
        return [b.code for b in drawback.blockers(facts(declaration, **kw))]

    missing = blockers({}, declaration_ref=None)
    for code in (
        "claim_type_missing",
        "declaration_missing",
        "import_transaction_missing",
        "import_date_missing",
    ):
        assert code in missing
    ok = {"import_transaction": "12345678901234", "import_date": "2025-06-01"}
    assert blockers(ok, claim_type="SAME_CONDITION") == []
    # Equivalent goods are exported within two years of release (SOR/96-42 s.4).
    late = {**ok, "import_date": "2024-11-30"}
    assert "exported_after_window" in blockers(late, claim_type="EQUIVALENT")
    assert "exported_after_window" not in blockers(late, claim_type="SAME_CONDITION")
    assert "import_date_missing" in blockers({**ok, "import_date": "2027-01-01"})


def test_ac1_drawback_steps_and_records() -> None:
    drawback = program("DRAWBACK")
    steps = " ".join(f"{s.name} {s.detail}" for s in drawback.steps)
    assert "K32" in steps
    assert "CARM" in steps
    assert any("K32A" in r for r in drawback.records)
    assert any("CAD transaction number" in r for r in drawback.records)
    params = {p.key: p for p in CA.parameters}
    assert params["drawback_interest_from_day"].value == "91"
    assert params["drawback_interest_from_day"].verify


# ------------------------------------------------------------------ AC2


def test_ac2_deferral_and_edc_sourced() -> None:
    relief = program("DUTY_DEFERRAL")
    assert relief.kind is ProgrammeKind.RELIEF
    assert relief.direction is TradeDirection.IMPORT
    assert {SOR_96_44, D7_4_1} <= set(relief.sources)
    assert relief.steps
    assert relief.records
    assert relief.relief is not None
    assert relief.relief.sources
    assert not relief.verified
    assert relief.verify
    # Its export deadlines are sourced (SOR/96-44 s.7), not invented, and never lapse a claim.
    windows = {t.code: t.windows[0] for t in relief.claim_types if t.windows} | {
        "": relief.windows[0]
    }
    assert windows[""].months == 48
    assert windows["EQUIVALENT"].months == 24
    assert windows["SPIRITS_WINE_BEER"].months == 60
    for w in windows.values():
        assert SOR_96_44 in w.sources
        assert not w.verified
        assert w.verify
        assert not w.lapses
        assert w.anchor is DeadlineAnchor.IMPORT_DATE
    # An import-side relief counts from the release date, else from its own CAD date.
    found = relief.deadline("PROCESSED", ClaimDates(date(2026, 3, 2)))
    assert found is not None
    assert found.on == date(2030, 3, 2)
    released = relief.deadline(
        "EQUIVALENT", ClaimDates(date(2026, 3, 9), facts={"import_date": "2026-03-02"})
    )
    assert released is not None
    assert released.on == date(2028, 3, 2)

    edc = program("EDC")
    assert edc.kind is ProgrammeKind.RELIEF
    assert ETA_S273_1 in edc.sources
    assert edc.steps
    assert edc.records
    assert edc.notes
    assert not edc.verified
    assert edc.verify
    # No claim window is sourced for the EDC program, so none is given.
    assert edc.windows == ()
    assert all(not t.windows for t in edc.claim_types)
    assert any("90%" in n for n in edc.notes)
    params = {p.key: p for p in CA.parameters}
    assert params["edc_export_revenue_min"].value == "90"
    assert params["edc_authorization_years"].value == "3"
    for key in (
        "edc_export_revenue_min",
        "edc_authorization_years",
        "duty_relief_record_retention",
    ):
        assert params[key].verify
        assert params[key].sources


def test_ac2_existing_codes_kept() -> None:
    codes = {p.code for p in CA.incentive_programs}
    assert {"DRAWBACK", "DUTY_DEFERRAL", "EDC", "EOPS", "BONDED_WAREHOUSE"} <= codes


# ------------------------------------------------------------------ AC3


def test_ac3_no_realisation_note() -> None:
    assert CA.realisation is None
    assert CA.realisation_for(TradeDirection.EXPORT) is None
    assert "No export-proceeds or exchange-control regime." in CA.notes
    anchors = register_anchors()
    assert "Canada has no export-proceeds or exchange-control regime" in anchors["CA-NO-PROCEEDS"]
    pack_source = (ROOT / "app" / "packs" / "ca" / "pack.py").read_text(encoding="utf-8")
    assert "TODO(verify): Canada has no export-proceeds or exchange-control regime" in pack_source


# ------------------------------------------------------------------ AC4


def test_ac4_ca_contents_clean() -> None:
    assert problems(CA) == []


@pytest.mark.parametrize(
    "key",
    [
        "pack:CA:programme:DRAWBACK",
        "pack:CA:window:DRAWBACK:..",
        "pack:CA:window:DRAWBACK/SPIRITS_WINE_BEER:..",
        "pack:CA:programme:DUTY_DEFERRAL",
        "pack:CA:window:DUTY_DEFERRAL:..",
        "pack:CA:window:DUTY_DEFERRAL/EQUIVALENT:..",
        "pack:CA:window:DUTY_DEFERRAL/SPIRITS_WINE_BEER:..",
        "pack:CA:programme:EDC",
        "pack:CA:parameter:drawback_interest_from_day",
        "pack:CA:parameter:duty_relief_cusma_report_days",
        "pack:CA:parameter:duty_relief_record_retention",
        "pack:CA:parameter:edc_export_revenue_min",
        "pack:CA:parameter:edc_authorization_years",
    ],
)
def test_ac4_every_unverified_datum_has_a_register_entry(key: str) -> None:
    assert key in {d.key for d in unverified_data()}
    covered = set().union(*register_anchors().values())
    assert key in covered
