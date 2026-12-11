"""HS editions of agreements' rules (#943): the shipped amended-subheading lists, every shipped
agreement's edition, `changed_since` / `is_changed`, and the fail-safe `check_edition`. Hermetic:
reads the packaged YAML files, no database. Changed and unchanged codes are picked from the
shipped lists at test time, never hard-coded."""

from __future__ import annotations

import re
from decimal import Decimal
from importlib import resources
from typing import Any

import pytest
import yaml

from app.rules.origin import hs_editions
from app.rules.origin.hs_editions import (
    HsEditionChangedError,
    amended,
    changed_since,
    check_edition,
    is_changed,
)
from app.rules.origin.loader import production_agreements
from app.rules.origin.model import Agreement, HsEdition, MaterialInput, OriginRule

EXPECTED_EDITIONS = {
    "EU-KR-FTA": HsEdition.HS2007,
    "EU-JP-EPA": HsEdition.HS2017,
    "GB-JP-CEPA": HsEdition.HS2017,
    "CPTPP": HsEdition.HS2012,
    "USMCA": HsEdition.HS2012,
    "EU-VN-FTA": HsEdition.HS2022,
    "IN-EFTA-TEPA": HsEdition.HS2022,
    "RCEP": HsEdition.HS2022,
}
SHIFT_RULES = [OriginRule.CC, OriginRule.CTH, OriginRule.CTSH, OriginRule.CTH_OR_RVC]


def raw() -> dict[str, Any]:
    text = resources.files("app.rules.origin").joinpath("hs_editions.yaml").read_text("utf-8")
    data: dict[str, Any] = yaml.safe_load(text)
    return data


def changed_code() -> str:
    """A code amended since HS 2007 (from the shipped lists)."""
    return min(changed_since(HsEdition.HS2007))


def unchanged_codes(count: int) -> list[str]:
    """6-digit codes whose heading holds no code amended since HS 2007, so they stay unchanged
    at 4 and at 6 digits (searched, not hard-coded)."""
    changed = changed_since(HsEdition.HS2007)
    headings = {c[:4] for c in changed}
    found: list[str] = []
    for chapter in range(1, 98):
        for heading in range(1, 100):
            four = f"{chapter:02d}{heading:02d}"
            if four not in headings:
                found.append(f"{four}10")
                if len(found) == count:
                    return found
    raise AssertionError("no unchanged headings")


def agreement(
    *, edition: HsEdition, rule: OriginRule, prefix: str, parties: list[str] | None = None
) -> Agreement:
    psr: dict[str, Any] = {"hs_prefix": prefix, "rule": rule}
    if rule in (OriginRule.RVC, OriginRule.CTH_OR_RVC):
        psr["rvc_pct"] = "40"
    return Agreement.model_validate(
        {
            "code": "SYNTH-HS",
            "name": "Synthetic",
            "parties": parties or ["IN", "EU"],
            "effective_from": "2021-01-01",
            "hs_edition": edition,
            "psr": [psr],
        }
    )


def inp(hs: str, origin: str | None = "CN") -> MaterialInput:
    return MaterialInput(hs_code=hs, origin=origin, value=Decimal(10))


# ================================================================ AC1: data file


def test_amended_lists_are_well_formed() -> None:
    data = raw()
    assert set(data) == {"HS2012", "HS2017", "HS2022"}
    for edition, entry in data.items():
        codes = entry["codes"]
        assert codes, edition
        assert all(isinstance(c, str) and re.fullmatch(r"\d{6}", c) for c in codes), edition
        assert codes == sorted(set(codes)), f"{edition}: sorted, no repeats"
    loaded = amended()
    assert {e: len(c) for e, c in loaded.items()} == {
        HsEdition(e): len(entry["codes"]) for e, entry in data.items()
    }


def test_every_list_cites_an_official_source() -> None:
    for edition, entry in raw().items():
        source = entry["source"]
        assert re.search(r"https://(www\.wcoomd\.org|unstats\.un\.org)/\S+", source), edition
        assert re.search(r"\(read \d{4}-\d{2}-\d{2}\)", source), edition
    text = resources.files("app.rules.origin").joinpath("hs_editions.yaml").read_text("utf-8")
    assert "TODO(verify): amended HS subheadings" in text


# ================================================================ AC2: model and data


def test_shipped_agreements_declare_their_hs_edition() -> None:
    catalog = production_agreements()
    assert {a.code: a.hs_edition for a in catalog.all() if a.code in EXPECTED_EDITIONS} == (
        EXPECTED_EDITIONS
    )
    folder = resources.files("app.rules.origin").joinpath("agreements")
    for code in EXPECTED_EDITIONS:
        name = code.lower().replace("-", "_") + ".yaml"
        assert "hs_edition:" in folder.joinpath(name).read_text("utf-8"), name
    # An agreement without the field defaults to HS 2022.
    plain = Agreement.model_validate(
        {
            "code": "SYNTH-X",
            "name": "Synthetic",
            "parties": ["IN"],
            "effective_from": "2021-01-01",
            "psr": [{"hs_prefix": "29", "rule": "CC"}],
        }
    )
    assert plain.hs_edition is HsEdition.HS2022


# ================================================================ AC3: changed_since


def test_changed_since_is_the_union_of_later_editions() -> None:
    lists = amended()
    assert changed_since(HsEdition.HS2022) == frozenset()
    assert changed_since(HsEdition.HS2017) == lists[HsEdition.HS2022]
    assert changed_since(HsEdition.HS2012) == lists[HsEdition.HS2017] | lists[HsEdition.HS2022]
    assert changed_since(HsEdition.HS2007) == (
        lists[HsEdition.HS2012] | lists[HsEdition.HS2017] | lists[HsEdition.HS2022]
    )
    # A code only the 2012 list holds is changed for HS 2007, not for HS 2012 or later.
    only_2012 = min(lists[HsEdition.HS2012] - lists[HsEdition.HS2017] - lists[HsEdition.HS2022])
    assert is_changed(HsEdition.HS2007, only_2012)
    assert not is_changed(HsEdition.HS2012, only_2012)
    assert not is_changed(HsEdition.HS2022, only_2012)
    # National digits after the sixth don't matter.
    assert is_changed(HsEdition.HS2007, only_2012 + "0090")
    assert not any(is_changed(HsEdition.HS2007, c) for c in unchanged_codes(5))


def test_heading_level_input_matches_any_changed_subheading() -> None:
    code = changed_code()
    assert is_changed(HsEdition.HS2007, code[:4])
    four = unchanged_codes(1)[0][:4]
    assert not is_changed(HsEdition.HS2007, four)


# ================================================================ AC4: check_edition


def test_check_edition_refuses_a_changed_product() -> None:
    code = changed_code()
    for rule in [*SHIFT_RULES, OriginRule.RVC, OriginRule.WO]:
        a = agreement(edition=HsEdition.HS2007, rule=rule, prefix=code[:2])
        with pytest.raises(HsEditionChangedError) as exc:
            check_edition(a, hs_code=code, inputs=[inp(code)])
        assert (exc.value.agreement, exc.value.edition) == ("SYNTH-HS", HsEdition.HS2007)
        assert (exc.value.hs_code, exc.value.index) == (code, None)
    # A product the agreement has no rule for is still refused when its code changed.
    a = agreement(edition=HsEdition.HS2007, rule=OriginRule.CTH, prefix="99")
    with pytest.raises(HsEditionChangedError):
        check_edition(a, hs_code=code, inputs=[])


@pytest.mark.parametrize("rule", SHIFT_RULES)
def test_check_edition_refuses_a_changed_non_originating_input_on_a_shift_rule(
    rule: OriginRule,
) -> None:
    product, fine = unchanged_codes(2)
    changed = changed_code()
    a = agreement(edition=HsEdition.HS2007, rule=rule, prefix=product[:2])
    # Index 0 is unchanged, 1 changed with an unknown origin, 2 changed from a non-party.
    inputs = [inp(fine), inp(changed, None), inp(changed, "CN")]
    with pytest.raises(HsEditionChangedError) as exc:
        check_edition(a, hs_code=product, inputs=inputs)
    assert (exc.value.hs_code, exc.value.index) == (changed, 1)
    # At heading level (4 digits) too.
    with pytest.raises(HsEditionChangedError) as exc:
        check_edition(a, hs_code=product, inputs=[inp(fine), inp(changed[:4], "CN")])
    assert (exc.value.hs_code, exc.value.index) == (changed[:4], 1)


def test_check_edition_ignores_originating_inputs_rvc_wo_and_hs2022() -> None:
    product = unchanged_codes(1)[0]
    changed = changed_code()
    # An originating input (party, or a region member) with a changed code.
    for origin in ("IN", "DE"):
        a = agreement(edition=HsEdition.HS2007, rule=OriginRule.CTH, prefix=product[:2])
        check_edition(a, hs_code=product, inputs=[inp(changed, origin)])
    # Cumulation countries count as originating too.
    cum = Agreement.model_validate(
        {
            **agreement(
                edition=HsEdition.HS2007, rule=OriginRule.CTH, prefix=product[:2]
            ).model_dump(),
            "cumulation": ["LK"],
        }
    )
    check_edition(cum, hs_code=product, inputs=[inp(changed, "LK")])
    # RVC and WO rules don't look at input codes.
    for rule in (OriginRule.RVC, OriginRule.WO):
        a = agreement(edition=HsEdition.HS2007, rule=rule, prefix=product[:2])
        check_edition(a, hs_code=product, inputs=[inp(changed, "CN"), inp(changed, None)])
    # An HS 2022 agreement is never refused, product or input.
    for rule in [*SHIFT_RULES, OriginRule.RVC, OriginRule.WO]:
        a = agreement(edition=HsEdition.HS2022, rule=rule, prefix=changed[:2])
        check_edition(a, hs_code=changed, inputs=[inp(changed, "CN"), inp(changed[:4], None)])
    # Each older edition only refuses codes amended after it.
    lists = amended()
    newest = min(lists[HsEdition.HS2022])
    a = agreement(edition=HsEdition.HS2017, rule=OriginRule.CTH, prefix=newest[:2])
    with pytest.raises(HsEditionChangedError):
        check_edition(a, hs_code=newest, inputs=[])
    only_2012 = min(lists[HsEdition.HS2012] - lists[HsEdition.HS2017] - lists[HsEdition.HS2022])
    a = agreement(edition=HsEdition.HS2012, rule=OriginRule.CTH, prefix=only_2012[:2])
    check_edition(a, hs_code=only_2012, inputs=[])


def test_amended_is_loaded_once() -> None:
    assert hs_editions.amended() is hs_editions.amended()
