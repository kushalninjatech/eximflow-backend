"""#739, hermetic: the agreement's accepted price bases, the FOB uplift on RVC thresholds and
per-party entry into force (model, engine and the shipped agreement files). Synthetic agreements
plus the real IN-EFTA-TEPA, CPTPP and RCEP data."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.rules.origin.engine import PriceBasisNotAcceptedError, evaluate
from app.rules.origin.loader import production_agreements
from app.rules.origin.model import (
    Agreement,
    MaterialInput,
    OriginResult,
    OriginStatus,
    PriceBasis,
)

EXW, FOB = PriceBasis.EXW, PriceBasis.FOB
PRICE = Decimal("100000")


def agreement(**kw: Any) -> Agreement:
    data: dict[str, Any] = {
        "code": "SYNTH-UNIT",
        "name": "Synthetic unit agreement",
        "parties": ["IN", "EU", "JP"],
        "effective_from": "2020-01-01",
        "de_minimis_pct": "10",
        "rvc_method": "build_down",
        "psr": [
            {"hs_prefix": "2905", "rule": "CTH_OR_RVC", "rvc_pct": "50"},
            {"hs_prefix": "290512", "rule": "RVC", "rvc_pct": "50"},
            {"hs_prefix": "2915", "rule": "CTSH"},
            {"hs_prefix": "2916", "rule": "RVC", "rvc_pct": "98"},
        ],
    }
    data.update(kw)
    return Agreement.model_validate(data)


def inp(hs: str, value: str, origin: str | None = "CN") -> MaterialInput:
    return MaterialInput(hs_code=hs, origin=origin, value=Decimal(value))


def run(a: Agreement, hs: str, *inputs: MaterialInput, basis: PriceBasis) -> OriginResult:
    return evaluate(a, hs_code=hs, price=PRICE, inputs=list(inputs), price_basis=basis)


def get(code: str) -> Agreement:
    found = production_agreements().get(code)
    assert found is not None, code
    return found


# ---------------------------------------------------------------- AC1: the agreement model


def test_defaults_and_in_force_from() -> None:
    plain = agreement()
    assert plain.price_bases == [EXW, FOB]
    assert plain.fob_rvc_uplift_pct == 0
    assert plain.party_entry_into_force == {}
    assert plain.in_force_from("IN") == date(2020, 1, 1)

    dated = agreement(
        price_bases=["EXW", "FOB"],
        fob_rvc_uplift_pct="5",
        # Keys are upper-cased; a member state of a region party is a party country.
        party_entry_into_force={"jp": "2021-03-01", "DE": None},
    )
    assert dated.fob_rvc_uplift_pct == Decimal(5)
    assert dated.party_entry_into_force == {"JP": date(2021, 3, 1), "DE": None}
    assert dated.in_force_from("JP") == date(2021, 3, 1)
    assert dated.in_force_from("DE") is None
    assert dated.in_force_from("IN") == date(2020, 1, 1)
    # Exactly effective_from is allowed.
    assert agreement(party_entry_into_force={"IN": "2020-01-01"}).in_force_from("IN") == date(
        2020, 1, 1
    )


@pytest.mark.parametrize(
    ("fields", "phrase"),
    [
        ({"price_bases": ["EXW", "EXW"]}, "price_bases repeated"),
        ({"price_bases": ["EXW"], "fob_rvc_uplift_pct": "5"}, "fob_rvc_uplift_pct needs FOB"),
        ({"party_entry_into_force": {"US": "2021-01-01"}}, "not a party"),
        # A region code is refused: per-member-state dates are the members' keys.
        ({"party_entry_into_force": {"EU": "2021-01-01"}}, "not a party"),
        ({"party_entry_into_force": {"JP": "2019-12-31"}}, "before effective_from"),
    ],
)
def test_invalid_new_fields_are_refused(fields: dict[str, Any], phrase: str) -> None:
    with pytest.raises(ValidationError, match=phrase):
        agreement(**fields)


# ---------------------------------------------------------------- AC2: the shipped data


def test_shipped_price_bases_and_party_dates() -> None:
    catalog = production_agreements()
    assert get("EU-KR-FTA").price_bases == [EXW]
    assert get("EU-VN-FTA").price_bases == [EXW]
    tepa = get("IN-EFTA-TEPA")
    assert (tepa.price_bases, tepa.fob_rvc_uplift_pct) == ([EXW, FOB], Decimal(5))

    cptpp = get("CPTPP")
    assert cptpp.effective_from == date(2018, 12, 30)
    assert cptpp.party_entry_into_force == {
        "VN": date(2019, 1, 14),
        "PE": date(2021, 9, 19),
        "MY": date(2022, 11, 29),
        "CL": date(2023, 2, 21),
        "BN": date(2023, 7, 12),
        # The latest date in the depositary's UK Accession Protocol table (CA): the UK is in force
        # with every Party only from then.
        "GB": date(2026, 9, 1),
    }
    assert cptpp.in_force_from("JP") == date(2018, 12, 30)

    rcep = get("RCEP")
    assert rcep.effective_from == date(2023, 1, 1)
    # RCEP Secretariat list: ID 2 Jan 2023, PH 2 Jun 2023; MM (3 Mar 2022) predates effective_from.
    assert rcep.party_entry_into_force == {"ID": date(2023, 1, 2), "PH": date(2023, 6, 2)}
    assert rcep.in_force_from("MM") == date(2023, 1, 1)


    # No official per-party date could be read: refused rather than guessed.
    assert rcep.party_entry_into_force == {"ID": None, "PH": None, "MM": None}

    special = {"EU-KR-FTA", "EU-VN-FTA", "IN-EFTA-TEPA", "CPTPP", "RCEP"}
    others = [a for a in catalog.all() if a.code not in special]
    assert others, "the other starter agreements load"
    for a in others:
        assert a.price_bases == [EXW, FOB], a.code
        assert a.fob_rvc_uplift_pct == 0, a.code
        assert a.party_entry_into_force == {}, a.code
    for a in catalog.all():
        # Every file still validates on a round trip through the model.
        assert Agreement.model_validate(a.model_dump()) == a


# ---------------------------------------------------------------- AC3: the engine


def test_unaccepted_basis_raises() -> None:
    exw_only = agreement(price_bases=["EXW"])
    with pytest.raises(PriceBasisNotAcceptedError) as caught:
        run(exw_only, "290512", inp("290519", "10000"), basis=FOB)
    assert (caught.value.agreement, caught.value.basis) == ("SYNTH-UNIT", FOB)
    # The default basis (EXW) keeps existing calls valid.
    result = evaluate(exw_only, hs_code="290512", price=PRICE, inputs=[inp("290519", "10000")])
    assert result.status is OriginStatus.PASS
    fob_only = agreement(price_bases=["FOB"])
    with pytest.raises(PriceBasisNotAcceptedError):
        evaluate(fob_only, hs_code="290512", price=PRICE, inputs=[])


def test_fob_uplift_raises_the_rvc_threshold_at_the_edge() -> None:
    a = agreement(fob_rvc_uplift_pct="5")
    # RVC exactly 55 on FOB: threshold 55, passes (equal passes).
    edge = run(a, "290512", inp("290519", "45000"), basis=FOB)
    assert edge.status is OriginStatus.PASS
    assert (edge.rvc_pct, edge.threshold_pct) == ("55.00", "55")
    assert "The price is FOB, so the threshold is 5 points higher: 55 %." in edge.explanation
    # One cent less value content fails.
    below = run(a, "290512", inp("290519", "45000.01"), basis=FOB)
    assert below.status is OriginStatus.FAIL
    assert below.threshold_pct == "55"


def test_exw_and_tariff_shift_lines_are_not_adjusted() -> None:
    a = agreement(fob_rvc_uplift_pct="5")
    exw = run(a, "290512", inp("290519", "48000"), basis=EXW)
    assert (exw.status, exw.threshold_pct) == (OriginStatus.PASS, "50")
    assert "FOB" not in exw.explanation
    # A CTSH-only line has no threshold to raise: same outcome on either basis.
    on_fob = run(a, "291511", inp("291512", "90000"), basis=FOB)
    on_exw = run(a, "291511", inp("291512", "90000"), basis=EXW)
    assert on_fob.status is on_exw.status is OriginStatus.PASS
    assert on_fob.threshold_pct is None
    assert on_fob.explanation == on_exw.explanation
    # Without an uplift, FOB changes nothing.
    plain = agreement()
    assert run(plain, "290512", inp("290519", "48000"), basis=FOB).threshold_pct == "50"


def test_uplift_is_capped_at_100() -> None:
    a = agreement(fob_rvc_uplift_pct="5")
    # 98 + 5 would be 103: capped at 100, so only no non-originating value passes.
    full = run(a, "291600", inp("291600", "1000", origin="IN"), basis=FOB)
    assert (full.status, full.threshold_pct) == (OriginStatus.PASS, "100")
    assert "threshold is 5 points higher: 100 %" in full.explanation
    short = run(a, "291600", inp("291500", "1"), basis=FOB)
    assert short.status is OriginStatus.FAIL


def test_in_efta_fob_edge_case_fails_where_exw_passes() -> None:
    tepa = get("IN-EFTA-TEPA")
    psr = tepa.rule_for("271012")
    assert psr is not None
    assert (psr.rule.value, psr.rvc_pct) == ("CTH_OR_RVC", Decimal(50))
    # One non-originating input in the same heading (no CTH) worth 48 %: RVC = 52.
    material = inp("271019", "48000", origin="US")
    exw = run(tepa, "271012", material, basis=EXW)
    assert (exw.status, exw.rvc_pct, exw.threshold_pct) == (OriginStatus.PASS, "52.00", "50")
    fob = run(tepa, "271012", material, basis=FOB)
    assert (fob.status, fob.threshold_pct) == (OriginStatus.FAIL, "55")
    assert "The price is FOB, so the threshold is 5 points higher: 55 %." in fob.explanation
