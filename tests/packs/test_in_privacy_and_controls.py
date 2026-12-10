"""India (#348): SCOMET as an export-control regime (data only, not wired into the IN pack) and the
cross-border transfer rules dated by phase (IT Act s.43A / SPDI Rules r.7 until the DPDP Act s.16
and DPDP Rules r.15 commence). Expected values are typed from the sources read on 2026-12-11:
DGFT Appendix 3 (SCOMET List as on 23.09.2025), G.S.R. 843(E) and 846(E) of 13.11.2025."""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta

import pytest

from app.packs.facts import ExportControlRegime, FactStatus
from app.packs.in_.export_controls import REGIMES, SCOMET
from app.packs.registry import get_pack
from app.services.pack_facts import residency
from tests.packs.deep import assert_deep
from tests.packs.pack_contents import export_control_problems, problems

TODAY = date(2026, 12, 11)
# 13.11.2025 (Gazette publication) plus eighteen months.
DPDP_COMMENCES = date(2027, 5, 13)


def test_ac1_scomet_regime_is_sourced() -> None:
    assert isinstance(SCOMET, ExportControlRegime)
    assert SCOMET.code == "SCOMET"
    assert SCOMET.authority == "DGFT"
    assert "Appendix 3" in SCOMET.list_name
    assert "Schedule 2" in SCOMET.list_name
    assert "ITC(HS)" in SCOMET.list_name
    assert "23.09.2025" in SCOMET.list_version
    assert "31/2025-26" in SCOMET.list_version
    assert SCOMET.not_listed_code is None
    assert SCOMET.legend_treatment is None
    assert SCOMET.status is FactStatus.TO_VERIFY
    assert any("dgft.gov.in" in s for s in SCOMET.provenance.sources)
    assert SCOMET.provenance.verify
    assert SCOMET.provenance.verify.strip()
    assert REGIMES == (SCOMET,)


# One real item code per category, quoted from Appendix 3 as on 23.09.2025.
LISTED = [
    pytest.param("0A101", id="cat0-0A101-uranium-natural"),
    pytest.param("1C001", id="cat1-1C001-phosgene"),
    pytest.param("1B001", id="cat1-1B001-cwc-schedule2"),
    pytest.param("2A001", id="cat2-2A001-bacillus-anthracis"),
    pytest.param("3A101", id="cat3-3A101-zirconium-beryllium-magnesium"),
    pytest.param("4A001", id="cat4-4A001-flow-forming-machines"),
    pytest.param("5A101", id="cat5-5A101-missile-rocket-systems"),
    pytest.param("6A001", id="cat6-6A001-smooth-bore-weapons"),
    pytest.param("6A001.a", id="cat6-6A001.a-rifles"),
    pytest.param("7A301", id="cat7-7A301-cmos-integrated-circuits"),
    pytest.param("8A101", id="cat8-8A101-fluorinated-components"),
    pytest.param("8C102.a", id="cat8-8C102.a-aluminides"),
]


@pytest.mark.parametrize("code", LISTED)
def test_ac2_scomet_code_shape(code: str) -> None:
    assert SCOMET.is_listed_code(code)
    assert SCOMET.accepts(code)


@pytest.mark.parametrize(
    "code",
    [
        pytest.param("", id="empty"),
        pytest.param("EAR99", id="ear99"),
        pytest.param("8a101", id="lower-case"),
        pytest.param(" 8A101", id="leading-space"),
        pytest.param("8A101" + ".a" * 14, id="33-characters"),
    ],
)
def test_ac2_scomet_code_shape_refuses(code: str) -> None:
    # The 33-character code has a listed shape; the 32-character cap refuses it.
    assert not SCOMET.is_listed_code(code)
    assert not SCOMET.accepts(code)


def test_ac3_scomet_contents_ok_and_in_unwired_and_deep() -> None:
    pack = get_pack("IN")
    wired = dataclasses.replace(pack, export_control_regimes=REGIMES)
    assert export_control_problems(wired) == []
    assert problems(wired) == []
    assert pack.export_control_regimes == ()
    assert_deep("IN")


def test_ac4_dpdp_transfers_dated_by_phase() -> None:
    pack = get_pack("IN")
    assert pack.residency is not None
    rules = {r.code: r for r in pack.residency.rules}
    assert set(rules) == {"DPDP_LOCALISATION", "IT_SPDI_TRANSFERS", "DPDP_TRANSFERS"}

    localisation = rules["DPDP_LOCALISATION"]
    assert localisation.status is FactStatus.VERIFIED
    assert localisation.effective_from is None
    assert localisation.effective_to is None

    spdi, dpdp = rules["IT_SPDI_TRANSFERS"], rules["DPDP_TRANSFERS"]
    assert dpdp.effective_from == DPDP_COMMENCES
    assert dpdp.effective_to is None
    assert spdi.effective_to is not None
    assert spdi.effective_to + timedelta(days=1) == dpdp.effective_from

    assert spdi.in_force(TODAY)
    assert not dpdp.in_force(TODAY)
    assert dpdp.in_force(DPDP_COMMENCES)
    assert not spdi.in_force(DPDP_COMMENCES)

    for rule in (spdi, dpdp):
        assert rule.status is FactStatus.TO_VERIFY
        assert any("meity.gov.in" in s or "egazette.gov.in" in s for s in rule.provenance.sources)
        assert rule.provenance.verify
        assert rule.provenance.verify.strip()


def test_ac4_dpdp_transfers_start_on_13_may_2027() -> None:
    pack = get_pack("IN")
    assert pack.residency is not None
    rules = {r.code: r for r in pack.residency.rules}
    spdi, dpdp = rules["IT_SPDI_TRANSFERS"], rules["DPDP_TRANSFERS"]
    assert not dpdp.in_force(date(2027, 5, 12))
    assert spdi.in_force(date(2027, 5, 12))
    assert dpdp.in_force(date(2027, 5, 13))
    assert not spdi.in_force(date(2027, 5, 13))


def test_ac5_residency_read_shows_phases() -> None:
    pack = get_pack("IN")
    read = residency(pack.residency, TODAY)
    assert read is not None
    by_code = {r.code: r for r in read.rules}
    assert set(by_code) == {"DPDP_LOCALISATION", "IT_SPDI_TRANSFERS", "DPDP_TRANSFERS"}
    assert by_code["IT_SPDI_TRANSFERS"].current is True
    assert by_code["DPDP_TRANSFERS"].current is False
    assert by_code["DPDP_TRANSFERS"].effective_from == DPDP_COMMENCES
    assert by_code["DPDP_LOCALISATION"].current is True
