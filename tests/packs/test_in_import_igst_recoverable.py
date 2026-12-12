"""India import IGST is recoverable (#1043): the IN levy facts mark IGST creditable as input tax
by default (CGST Act s.2(62)(a), s.16(1); CGST Rules r.36(1)(d)) and BCD/SWS not; the conditions
an importer must meet are registered to verify; #971's AC2 example recovers 194850."""

from __future__ import annotations

import re
import uuid
from decimal import Decimal
from urllib.parse import urlparse

from app.packs.facts import FactStatus
from app.packs.in_.facts import CUSTOMS_VALUE_RULES
from app.packs.registry import get_pack
from app.services.import_side.duties import LineInput, compute_levies
from scripts import verify_report as vr

IN_RULE = CUSTOMS_VALUE_RULES[0]
READ_DATE = re.compile(r"read \d{4}-\d{2}-\d{2}")
D = Decimal


def _gov_cbic(source: str) -> bool:
    host = (urlparse(source.split(" ")[0]).hostname or "").lower()
    return host == "taxinformation.cbic.gov.in"


def test_igst_recoverable_bcd_and_sws_not() -> None:
    recoverable = {lv.code: lv.recoverable for lv in IN_RULE.levies}
    assert recoverable["IGST"] is True
    assert recoverable["BCD"] is False
    assert recoverable["SWS"] is False


def test_recoverability_cites_cbic_text_with_read_dates() -> None:
    for lv in IN_RULE.levies:
        cited = [s for s in lv.provenance.sources if _gov_cbic(s)]
        assert cited, lv.code
        assert all(READ_DATE.search(s) for s in cited), lv.code
        # the input tax definition (s.2(62)) decides all three
        assert any("s.2(62)" in s for s in cited), lv.code
    igst = next(lv for lv in IN_RULE.levies if lv.code == "IGST")
    assert any("rule36" in s and "r.36(1)(d)" in s for s in igst.provenance.sources)


def test_rule_note_states_the_default_and_leaves_eligibility_to_the_importer() -> None:
    [note] = [n for n in IN_RULE.notes if "IGST is recoverable by default" in n]
    assert "s.16(1)" in note
    assert "r.36(1)(d)" in note
    assert "s.17(5)" in note
    assert "importer's call" in note


def test_conditions_registered_to_verify() -> None:
    params = {p.key: p for p in get_pack("IN").parameters}
    param = params["import_igst_input_tax_credit"]
    assert param.value == "creditable"
    assert param.verify
    assert "s.17(5)" in param.verify
    assert all(_gov_cbic(s) and READ_DATE.search(s) for s in param.sources)
    # published alongside the earlier parameters, not instead of them
    assert "customs_duty_waiver_max" in params
    items = {i.id: i for i in vr.load_register().items}
    item = items["IN-IMPORT-IGST-ITC"]
    assert item.expert == "tax adviser"
    assert "read 2026-12-12" in item.source
    assert "pack:IN:parameter:import_igst_input_tax_credit" in {
        a.data for a in item.anchors if a.data
    }
    keys = {d.key for d in vr.unverified_data()}
    assert "pack:IN:parameter:import_igst_input_tax_credit" in keys


def test_levy_facts_keep_their_status() -> None:
    # recoverability rides on the cited statute; the levy facts stay as they were
    assert {lv.status for lv in IN_RULE.levies} == {FactStatus.VERIFIED}


def test_971_ac2_example_recovers_the_igst() -> None:
    """#971's example: CIF 1,000,000 INR, BCD 7.5 %, IGST 18 %, origin CN."""
    line = LineInput(
        line_id=uuid.uuid4(),
        line_no=1,
        customs_value=D("1000000"),
        levy_rates={"BCD": "7.5", "IGST": "18"},
    )
    [result] = compute_levies(IN_RULE, "INR", [line], {}, export_country="CN")
    amounts = {x.levy_code: x.amount for x in result.levies}
    assert amounts == {"BCD": D("75000.00"), "SWS": D("7500.00"), "IGST": D("194850.00")}
    recoverable = sum((x.amount for x in result.levies if x.recoverable is True), D(0))
    assert recoverable == D("194850.0000")
    cost = sum((x.amount for x in result.levies if x.recoverable is not True), D(0))
    assert cost == D("82500.00")
