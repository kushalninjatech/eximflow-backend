"""Refund, drawback, incentive and relief programmes as effective-dated pack data (ADR 0126):
every programme in every pack is well formed, and the claim windows, claim types and rules of the
documented ones (US drawback, CN VAT rebate, EU inward processing, MX IMMEX, IN) say what their
primary sources say."""

from __future__ import annotations

import itertools
import re
from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import TradeDirection
from app.packs.base import (
    ClaimDates,
    ClaimType,
    ClaimWindow,
    DeadlineAnchor,
    IncentiveFacts,
    IncentiveProgram,
    ProgrammeKind,
    ReliefTerms,
    add_months,
)
from app.packs.registry import get_pack, list_packs

PROGRAMMES = [(pack, p) for pack in list_packs() for p in pack.incentive_programs]
IDS = [f"{pack.code}-{p.code}" for pack, p in PROGRAMMES]
WINDOWS = [
    (f"{pack.code}-{p.code}{'/' + t.code if t else ''}-{n}", w)
    for pack, p in PROGRAMMES
    for t in (None, *p.claim_types)
    for n, w in enumerate(t.windows if t else p.windows)
]
FACT_KEY = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
CLAIM_TYPE = re.compile(r"^[A-Z][A-Z0-9_]{1,31}$")  # the incentive_claims CHECK (0064)
PROGRAMME = re.compile(r"^[A-Z][A-Z0-9_]{1,47}$")
SOURCE = re.compile(r"^https://\S+$")


def facts(declaration: dict[str, object] | None = None, **kw: object) -> IncentiveFacts:
    base: dict[str, object] = {
        "programme": "X",
        "declaration_ref": "D-1",
        "declaration_date": date(2026, 11, 2),
        "declaration": declaration or {},
        "invoice_ref": None,
        "invoice_amount": None,
        "invoice_currency": None,
        "realised": False,
        "today": date(2026, 12, 2),
    }
    base.update(kw)
    return IncentiveFacts(**base)  # type: ignore[arg-type]


def program(code: str, iso2: str) -> IncentiveProgram:
    found = get_pack(iso2).incentive_program(code)
    assert found is not None, (iso2, code)
    return found


def user_texts(p: IncentiveProgram) -> list[str]:
    texts = [p.name, *p.notes, *p.records]
    texts += [t for s in p.steps for t in (s.name, s.by, s.detail)]
    texts += [t for c in p.claim_types for t in (c.name, c.basis, *c.records, *c.notes)]
    texts += [w.basis for w in (*p.windows, *(w for t in p.claim_types for w in t.windows))]
    if p.relief:
        r = p.relief
        texts += [r.authorisation_label, r.debit, r.discharge, r.closing]
    return texts


# ------------------------------------------------------------------ every programme, every pack


@pytest.mark.parametrize(("pack", "p"), PROGRAMMES, ids=IDS)
def test_programme_is_well_formed(pack: object, p: IncentiveProgram) -> None:
    assert PROGRAMME.fullmatch(p.code)
    assert isinstance(p.kind, ProgrammeKind)
    assert p.name.strip()
    assert all(SOURCE.fullmatch(s) for s in p.sources)
    assert all(FACT_KEY.fullmatch(f) for f in p.declaration_fields)
    if p.effective_from and p.effective_to:
        assert p.effective_from <= p.effective_to
    assert p.verified or p.verify
    assert all(CLAIM_TYPE.fullmatch(t.code) and t.name and t.basis for t in p.claim_types)
    assert len({t.code for t in p.claim_types}) == len(p.claim_types)


@pytest.mark.parametrize(("pack", "p"), PROGRAMMES, ids=IDS)
def test_documented_programmes_cite_sources(pack: object, p: IncentiveProgram) -> None:
    documented = p.windows or p.claim_types or p.steps or p.records or p.relief
    assert not documented or p.sources


@pytest.mark.parametrize(("pack", "p"), PROGRAMMES, ids=IDS)
def test_relief_terms_only_on_reliefs(pack: object, p: IncentiveProgram) -> None:
    if p.relief is None:
        return
    assert p.kind is ProgrammeKind.RELIEF
    assert FACT_KEY.fullmatch(p.relief.authorisation_fact)
    assert p.relief.sources
    assert all(SOURCE.fullmatch(s) for s in p.relief.sources)
    assert p.relief.closing
    assert p.relief.discharge
    assert p.relief.debit


@pytest.mark.parametrize(("pack", "p"), PROGRAMMES, ids=IDS)
def test_programme_copy_is_clean(pack: object, p: IncentiveProgram) -> None:
    for text in user_texts(p):
        assert not re.search(r"\bagents?\b", text, re.IGNORECASE), text
        assert "TODO" not in text


@pytest.mark.parametrize("pack", list_packs(), ids=[p.code for p in list_packs()])
def test_programme_codes_unique_per_pack(pack: object) -> None:
    codes = [p.code for p in pack.incentive_programs]  # type: ignore[attr-defined]
    assert len(codes) == len(set(codes))


@pytest.mark.parametrize(("name", "w"), WINDOWS, ids=[n for n, _ in WINDOWS])
def test_window_is_dated_and_sourced(name: str, w: ClaimWindow) -> None:
    assert w.sources
    assert all(SOURCE.fullmatch(s) for s in w.sources)
    assert w.basis.strip()
    assert (w.months or w.days) or w.next_year_by
    if w.effective_from and w.effective_to:
        assert w.effective_from <= w.effective_to
    assert w.verified or w.verify


@pytest.mark.parametrize(("pack", "p"), PROGRAMMES, ids=IDS)
def test_windows_never_overlap(pack: object, p: IncentiveProgram) -> None:
    for windows in (p.windows, *(t.windows for t in p.claim_types)):
        spans = sorted((w.effective_from or date.min, w.effective_to or date.max) for w in windows)
        for (_, end), (start, _) in itertools.pairwise(spans):
            assert end < start


def test_every_documented_pack_has_kinds_that_fit_its_direction() -> None:
    """Import-side programmes are reliefs or refunds of import duty, never export incentives."""
    for _, p in PROGRAMMES:
        if p.direction is TradeDirection.IMPORT:
            assert p.kind in {ProgrammeKind.RELIEF, ProgrammeKind.REFUND}, p.code


# ------------------------------------------------------------------ framework rules


def test_add_months_clamps_to_month_end() -> None:
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)
    assert add_months(date(2026, 11, 30), 3) == date(2027, 2, 28)
    assert add_months(date(2024, 2, 29), 60) == date(2029, 2, 28)
    assert add_months(date(2026, 5, 15), 0) == date(2026, 5, 15)


SRC = ("https://example.org/rule",)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"months": 0},  # neither a period nor a day
        {"months": 6, "next_year_by": (4, 30)},  # both
        {"months": 121},
        {"days": 400},
        {"next_year_by": (2, 30)},
        {"next_year_by": (2, 29)},
        {"months": 6, "sources": ()},
        {"months": 6, "sources": ("http://insecure.example",)},
        {"months": 6, "effective_from": date(2026, 2, 1), "effective_to": date(2026, 1, 1)},
        {"months": 6, "verified": False},  # unverified without saying what to check
    ],
)
def test_window_validation(kwargs: dict[str, object]) -> None:
    args: dict[str, object] = {"anchor": DeadlineAnchor.EXPORT_DATE, "basis": "b", "sources": SRC}
    args.update(kwargs)
    with pytest.raises((ValueError, TypeError)):
        ClaimWindow(**args)  # type: ignore[arg-type]


def test_window_deadlines() -> None:
    six = ClaimWindow(DeadlineAnchor.EXPORT_DATE, "b", SRC, months=6, days=10)
    assert six.deadline(date(2026, 8, 31)) == date(2027, 3, 10)
    april = ClaimWindow(DeadlineAnchor.EXPORT_DATE, "b", SRC, next_year_by=(4, 30))
    assert april.deadline(date(2026, 1, 1)) == date(2027, 4, 30)
    assert april.deadline(date(2026, 12, 31)) == date(2027, 4, 30)


def _window(start: date | None, end: date | None) -> ClaimWindow:
    return ClaimWindow(
        DeadlineAnchor.EXPORT_DATE, "b", SRC, months=1, effective_from=start, effective_to=end
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"windows": (_window(None, date(2026, 6, 30)), _window(date(2026, 6, 30), None))},
        {"windows": (_window(None, None), _window(date(2027, 1, 1), None))},
        {"windows": (_window(None, None),), "sources": ()},  # documented without sources
        {"sources": ("http://insecure.example",)},
        {"relief": ReliefTerms("A", "d", "x", "c", SRC)},  # relief terms on an incentive
        {"effective_from": date(2027, 1, 1), "effective_to": date(2026, 1, 1)},
        {"verified": False},
        {"claim_types": (ClaimType("A", "a", "b"), ClaimType("A", "a2", "b2"))},
        {
            "claim_types": (
                ClaimType("A", "a", "b", windows=(_window(None, None), _window(None, None))),
            )
        },
    ],
)
def test_programme_validation(kwargs: dict[str, object]) -> None:
    args: dict[str, object] = {"kind": ProgrammeKind.INCENTIVE, "sources": SRC}
    args.update(kwargs)
    with pytest.raises(ValueError, match=r"\w"):
        IncentiveProgram("X", "x", **args)  # type: ignore[arg-type]


def test_windows_meeting_end_to_start_are_fine() -> None:
    p = IncentiveProgram(
        "X",
        "x",
        kind=ProgrammeKind.REFUND,
        sources=SRC,
        windows=(_window(None, date(2026, 6, 30)), _window(date(2026, 7, 1), None)),
    )
    assert p.deadline(None, ClaimDates(date(2026, 6, 30))).on == date(2026, 7, 30)  # type: ignore[union-attr]
    assert p.deadline(None, ClaimDates(date(2026, 7, 1))).window.effective_from == date(2026, 7, 1)  # type: ignore[union-attr]
    assert p.deadline(None, ClaimDates(None)) is None


def test_anchor_falls_back_to_earlier_dates() -> None:
    """Exit -> clearance -> declaration date: a deadline is never later than the legal one."""
    p = IncentiveProgram("X", "x", kind=ProgrammeKind.REFUND)
    d = date(2026, 3, 1)
    exit_ = DeadlineAnchor.EXIT_DATE
    assert p.anchor_date(exit_, ClaimDates(d)) == d
    assert p.anchor_date(exit_, ClaimDates(d, cleared_on=date(2026, 3, 2))) == date(2026, 3, 2)
    full = ClaimDates(d, cleared_on=date(2026, 3, 2), exited_on=date(2026, 3, 5))
    assert p.anchor_date(exit_, full) == date(2026, 3, 5)
    assert p.anchor_date(DeadlineAnchor.EXPORT_DATE, full) == d


def test_import_anchor_reads_the_fact_or_an_import_declaration() -> None:
    export = IncentiveProgram("X", "x", kind=ProgrammeKind.DRAWBACK)
    relief = IncentiveProgram("Y", "y", TradeDirection.IMPORT, kind=ProgrammeKind.RELIEF)
    imp = DeadlineAnchor.IMPORT_DATE
    d = date(2026, 3, 1)
    assert export.anchor_date(imp, ClaimDates(d)) is None
    assert export.anchor_date(imp, ClaimDates(d, facts={"import_date": "2025-01-31"})) == date(
        2025, 1, 31
    )
    assert export.anchor_date(imp, ClaimDates(d, facts={"import_date": "31/01/2025"})) is None
    assert export.anchor_date(imp, ClaimDates(d, facts={"import_date": 20250131})) is None
    assert relief.anchor_date(imp, ClaimDates(d)) == d
    assert relief.anchor_date(imp, ClaimDates(d, facts={"import_date": "2026-02-01"})) == date(
        2026, 2, 1
    )


# ------------------------------------------------------------------ US: duty drawback


US_DRAWBACK = program("DRAWBACK", "US")


def test_us_drawback_types_follow_19_usc_1313() -> None:
    assert US_DRAWBACK.kind is ProgrammeKind.DRAWBACK
    bases = {t.code: t.basis for t in US_DRAWBACK.claim_types}
    assert bases == {
        "MANUFACTURING_DIRECT": "19 USC 1313(a); 19 CFR 190.21",
        "MANUFACTURING_SUBSTITUTION": "19 USC 1313(b); 19 CFR 190.22",
        "REJECTED": "19 USC 1313(c); 19 CFR 190.41",
        "UNUSED_DIRECT": "19 USC 1313(j)(1); 19 CFR 190.31",
        "UNUSED_SUBSTITUTION": "19 USC 1313(j)(2); 19 CFR 190.32",
        "PETROLEUM": "19 USC 1313(p)",
    }
    assert "https://www.law.cornell.edu/uscode/text/19/1313" in US_DRAWBACK.sources
    # The drawback parameters, not the pack's whole parameter list: other US tickets (#183's de
    # minimis dates) append parameters of their own.
    params = {p.key: p.value for p in get_pack("US").parameters if p.key.startswith("drawback_")}
    assert params == {
        "drawback_refund_share": "99",
        "drawback_deemed_liquidation": "1",
        "drawback_record_retention": "3",
    }


@pytest.mark.parametrize(
    ("imported", "deadline"),
    [
        ("2024-03-15", date(2029, 3, 15)),
        ("2024-02-29", date(2029, 2, 28)),
        ("2022-12-31", date(2027, 12, 31)),
    ],
)
def test_us_drawback_deadline_is_five_years_from_import(imported: str, deadline: date) -> None:
    dates = ClaimDates(date(2026, 11, 2), facts={"import_date": imported})
    found = US_DRAWBACK.deadline("UNUSED_DIRECT", dates)
    assert found is not None
    assert found.on == deadline
    assert found.window.verified


def test_only_hard_windows_lapse() -> None:
    """US drawback claims not filed in 5 years are abandoned; China allows late claims with
    proceeds (36 months), India's IGST refund window isn't treated as lapsing."""
    assert all(w.lapses for w in US_DRAWBACK.windows)
    assert not any(w.lapses for w in program("VAT_REBATE", "CN").windows)
    assert not any(w.lapses for w in program("IGST_REFUND", "IN").windows)


def test_us_drawback_has_no_deadline_without_the_import_date() -> None:
    assert US_DRAWBACK.deadline("UNUSED_DIRECT", ClaimDates(date(2026, 11, 2))) is None


def _us_codes(declaration: dict[str, object], **kw: object) -> list[str]:
    return [b.code for b in US_DRAWBACK.blockers(facts(declaration, **kw))]


def test_us_drawback_blockers() -> None:
    assert _us_codes({}, declaration_ref=None) == [
        "claim_type_missing",
        "declaration_missing",
        "import_entry_missing",
        "import_date_missing",
    ]
    ok = {"import_entry": "ABC-1234567-8 / 001", "import_date": "2024-03-15"}
    assert _us_codes(ok, claim_type="UNUSED_DIRECT") == []
    assert _us_codes({**ok, "import_date": "2027-01-01"}, claim_type="UNUSED_DIRECT") == [
        "import_date_missing"  # a future import date isn't a date the goods came in
    ]
    assert _us_codes({**ok, "import_date": "15/03/2024"}, claim_type="REJECTED") == [
        "import_date_missing"
    ]
    assert _us_codes({**ok, "import_entry": "  "}, claim_type="REJECTED") == [
        "import_entry_missing"
    ]


@pytest.mark.parametrize(
    ("claim_type", "exported", "blocked"),
    [
        ("UNUSED_DIRECT", date(2026, 3, 15), False),  # exactly 5 years
        ("UNUSED_DIRECT", date(2026, 3, 16), True),
        ("REJECTED", date(2026, 6, 1), True),
        ("MANUFACTURING_DIRECT", date(2026, 6, 1), False),  # no export limit in the rule
        ("UNUSED_SUBSTITUTION", date(2026, 6, 1), False),
    ],
)
def test_us_unused_and_rejected_must_leave_within_five_years(
    claim_type: str, exported: date, blocked: bool
) -> None:
    declaration = {"import_entry": "E-1", "import_date": "2021-03-15"}
    found = _us_codes(declaration, claim_type=claim_type, declaration_date=exported)
    assert ("exported_after_window" in found) is blocked


# ------------------------------------------------------------------ CN: export VAT rebate


CN_REBATE = program("VAT_REBATE", "CN")


@pytest.mark.parametrize(
    ("exported", "deadline", "verified"),
    [
        (date(2026, 1, 1), date(2027, 4, 30), True),
        (date(2026, 12, 31), date(2027, 4, 30), True),
        (date(2025, 12, 31), date(2026, 4, 30), False),  # earlier rules, still to confirm
    ],
)
def test_cn_rebate_deadline_is_30_april_of_the_next_year(
    exported: date, deadline: date, verified: bool
) -> None:
    found = CN_REBATE.deadline("EXEMPT_REFUND", ClaimDates(exported))
    assert found is not None
    assert (found.on, found.window.verified) == (deadline, verified)


def test_cn_rebate_methods_and_records() -> None:
    assert CN_REBATE.kind is ProgrammeKind.REFUND
    assert [t.code for t in CN_REBATE.claim_types] == ["EXEMPT_CREDIT_REFUND", "EXEMPT_REFUND"]
    assert any("10 years" in r for r in CN_REBATE.records)
    codes = [b.code for b in CN_REBATE.blockers(facts(declaration_ref=None))]
    assert codes == ["claim_type_missing", "declaration_missing"]
    assert CN_REBATE.blockers(facts(claim_type="exempt_refund")) == ()


# ------------------------------------------------------------------ EU and MX: reliefs


def test_eu_inward_processing_is_a_relief_without_a_fixed_window() -> None:
    ip = program("INWARD_PROCESSING", "DE")
    assert (ip.kind, ip.direction) == (ProgrammeKind.RELIEF, TradeDirection.IMPORT)
    assert ip.windows == ()
    assert ip.claim_types == ()
    assert ip.relief is not None
    assert "30 days" in ip.relief.closing
    assert ip.deadline(None, ClaimDates(date(2026, 5, 1))) is None
    assert [b.code for b in ip.blockers(facts())] == ["authorisation_missing"]
    assert ip.blockers(facts({"authorisation_ref": "IPO-DE-123"})) == ()
    assert get_pack("FR").incentive_program("INWARD_PROCESSING") is ip


@pytest.mark.parametrize(
    ("claim_type", "deadline"),
    [("INPUTS", date(2027, 11, 2)), ("CONTAINERS", date(2028, 5, 2)), ("MACHINERY", None)],
)
def test_mx_immex_stay_counts_from_the_temporary_import(
    claim_type: str, deadline: date | None
) -> None:
    immex = program("IMMEX", "MX")
    assert immex.kind is ProgrammeKind.RELIEF
    found = immex.deadline(claim_type, ClaimDates(date(2026, 5, 2)))
    assert (found.on if found else None) == deadline


def test_mx_immex_blockers() -> None:
    immex = program("IMMEX", "MX")
    codes = [b.code for b in immex.blockers(facts())]
    assert codes == ["claim_type_missing", "authorisation_missing"]
    assert immex.blockers(facts({"authorisation_ref": "IMMEX-1"}, claim_type="INPUTS")) == ()


# ------------------------------------------------------------------ IN


def test_in_programme_kinds() -> None:
    kinds = {p.code: p.kind for p in get_pack("IN").incentive_programs}
    assert kinds == {
        "RODTEP": ProgrammeKind.INCENTIVE,
        "ROSCTL": ProgrammeKind.INCENTIVE,
        "DRAWBACK": ProgrammeKind.DRAWBACK,
        "ADVANCE_AUTHORISATION": ProgrammeKind.RELIEF,
        "EPCG": ProgrammeKind.RELIEF,
        "IGST_REFUND": ProgrammeKind.REFUND,
        "EOU_SEZ": ProgrammeKind.RELIEF,
    }


def test_in_igst_refund_window_counts_from_departure() -> None:
    igst = program("IGST_REFUND", "IN")
    full = ClaimDates(date(2026, 11, 2), cleared_on=date(2026, 11, 3), exited_on=date(2026, 11, 9))
    assert igst.deadline(None, full).on == date(2028, 11, 9)  # type: ignore[union-attr]
    assert igst.deadline(None, ClaimDates(date(2026, 11, 2))).on == date(2028, 11, 2)  # type: ignore[union-attr]


def test_rodtep_ends_with_the_notified_scheme_period() -> None:
    rodtep = program("RODTEP", "IN")
    assert rodtep.effective_to == date(2026, 12, 31)
    later = facts({"rodtep_claimed": True}, declaration_date=date(2027, 1, 4))
    assert [b.code for b in rodtep.blockers(later)] == ["programme_not_in_force"]
    assert rodtep.blockers(facts({"rodtep_claimed": True})) == ()


def test_an_unverified_end_date_never_blocks() -> None:
    rosctl = program("ROSCTL", "IN")
    assert not rosctl.verified
    assert rosctl.verify
    assert rosctl.blockers(facts(declaration_date=date(2027, 2, 1))) == ()


def test_in_drawback_is_marked_to_verify() -> None:
    drawback = program("DRAWBACK", "IN")
    assert not drawback.verified
    assert "G.S.R. 1177(E)" in (drawback.verify or "")


def test_advance_authorisation_relief_terms() -> None:
    aa = program("ADVANCE_AUTHORISATION", "IN")
    assert aa.relief is not None
    assert "18 months" in aa.relief.discharge
    assert "six months" in aa.relief.closing


def test_rate_results_keep_their_decimal_precision() -> None:
    """Sanity check that pack-side money stays Decimal, never float."""
    assert isinstance(get_pack("US").parameters[0].value, str)
    assert Decimal(get_pack("US").parameters[0].value) == Decimal(99)
