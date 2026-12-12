"""Pack depth per capability (ADR 0127): computed from each pack's own data, the same shape for
every pack, and honest (a capability is deep only when the pack checks or computes it)."""

from __future__ import annotations

import dataclasses

import pytest

from app.packs.base import ChecksumStatus, ClaimWindow, DeadlineAnchor, ProgrammeKind
from app.packs.coverage import Capability, Depth, coverage
from app.packs.registry import get_pack, list_packs
from app.packs.tariff_registry import tariff_data

PACKS = list_packs()


def depths(code: str) -> dict[str, str]:
    pack = get_pack(code)
    return {c.capability.value: c.depth.value for c in coverage(pack, tariff_data(pack.country))}


@pytest.mark.parametrize("pack", PACKS, ids=[p.code for p in PACKS])
def test_every_pack_reports_every_capability(pack: object) -> None:
    found = coverage(pack, tariff_data(pack.country))  # type: ignore[attr-defined]
    assert [c.capability for c in found] == list(Capability)
    assert all(c.basis.strip() for c in found)
    assert all(isinstance(c.depth, Depth) for c in found)


# The expected table is the coverage page; a change here is a product statement, review it.
EXPECTED = {
    "_global": "none basic basic none none basic basic",
    "IN": "deep deep deep deep deep standard standard",
    "US": "basic standard deep deep none standard standard",
    "CN": "deep deep standard deep none basic basic",
    "EU": "deep standard deep standard none standard standard",
    "MX": "standard standard deep standard none standard standard",
    "CA": "standard standard deep deep none standard standard",
    "AE": "basic standard deep basic none standard standard",
    "JP": "deep standard standard basic none standard standard",
    "NG": "basic standard standard basic none basic basic",
}


@pytest.mark.parametrize(("code", "row"), EXPECTED.items())
def test_coverage_table(code: str, row: str) -> None:
    assert list(depths(code).values()) == row.split()


def test_member_states_share_the_eu_coverage() -> None:
    assert depths("DE") == depths("FR") == depths("EU")


def test_incentive_depth_follows_the_data() -> None:
    us = get_pack("US")
    drawback = us.incentive_program("DRAWBACK")
    assert drawback is not None
    # Without its claim windows the drawback programme is documented, not tracked.
    plain = dataclasses.replace(drawback, windows=())
    stripped = dataclasses.replace(us, incentive_programs=(plain,))
    (incentives,) = [c for c in coverage(stripped, None) if c.capability is Capability.INCENTIVES]
    assert incentives.depth is Depth.STANDARD
    # A relief with windows and rules doesn't make the tracker deep: no money is tracked.
    window = ClaimWindow(DeadlineAnchor.IMPORT_DATE, "b", ("https://example.org",), months=18)
    relief = dataclasses.replace(
        drawback, kind=ProgrammeKind.RELIEF, windows=(window,), claim_types=()
    )
    only_relief = dataclasses.replace(us, incentive_programs=(relief,))
    (incentives,) = [
        c for c in coverage(only_relief, None) if c.capability is Capability.INCENTIVES
    ]
    assert incentives.depth is Depth.STANDARD


def test_tax_id_depth_follows_the_check_digit_status() -> None:
    mx = get_pack("MX")
    assert {t.checksum for t in mx.tax_ids} == {ChecksumStatus.UNOFFICIAL}
    (tax,) = [c for c in coverage(mx, None) if c.capability is Capability.TAX_IDS]
    assert tax.depth is Depth.STANDARD
    assert "RFC" in tax.basis


def test_tariff_rates_make_tariff_deep() -> None:
    cn = get_pack("CN")
    (tariff,) = [c for c in coverage(cn, tariff_data("CN")) if c.capability is Capability.TARIFF]
    assert tariff.depth is Depth.DEEP
    assert "VAT_REBATE" in tariff.basis
    (without,) = [c for c in coverage(cn, None) if c.capability is Capability.TARIFF]
    assert without.depth is Depth.STANDARD
