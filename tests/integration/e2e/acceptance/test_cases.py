"""The per-country harness of the 13-step acceptance test: discovery of case files, selecting
cases with `ACCEPTANCE_CASES`, step marks, the `PackCase` contract and the payloads the IN and DE
cases build. Hermetic (no step runs); the collection checks run pytest in a subprocess."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.integration.e2e import test_core_v1_acceptance as acceptance
from tests.integration.e2e.acceptance import cases
from tests.integration.e2e.acceptance.case import (
    UNCHECKED,
    Certificate,
    PackCase,
    pack_fact_problems,
)
from tests.integration.e2e.acceptance.cases.de import DE_CASE
from tests.integration.e2e.acceptance.cases.in_ import IN_CASE
from tests.integration.e2e.acceptance.marks import (
    NotRequired,
    XFail,
    check_step_marks,
    not_required,
    pytest_marks,
    step_of,
    xfail,
)

ROOT = Path(__file__).resolve().parents[4]
ACCEPTANCE = "tests/integration/e2e/test_core_v1_acceptance.py"
STEP_TESTS = (
    "test_step_01_sign_up_company_registrations_bank_letterhead_and_team",
    "test_step_02_import_50_parties_and_30_products_fixing_two_errors",
    "test_step_02b_import_the_open_book",
    "test_step_03_enquiry_cost_sheet_quotation_emailed_and_revised",
    "test_step_04_sales_order_with_buyer_po_proforma_and_30pct_advance",
    "test_step_05_supplier_po_from_the_order_and_cargo_ready",
    "test_step_06_shipment_booking_containers_packing_list_vgm_and_si",
    "test_step_07_ci_pl_bill_of_exchange_and_covering_letter_finalised_ci_revised",
    "test_step_07b_paid_advance_deducted_and_only_the_balance_drawn_under_the_lc",
    "test_step_08_bl_draft_approved_and_issued_customs_declaration_cleared_and_exited",
    "test_step_09_documents_presented_under_the_lc_discrepancy_recorded_and_resolved",
    "test_step_10_commercial_invoice_balance_receipt_with_charges_ageing_to_zero",
    "test_step_10b_the_advance_applied_and_the_buyers_account_settled",
    "test_step_11_irm_ebrc_incentives_recorded_and_the_shipment_closed",
    "test_step_12_order_book_export_register_ageing_and_realisation_exported_to_xlsx",
    "test_step_13_every_step_is_in_the_records_history_and_every_document_downloads",
)

# A synthetic third country, written as an E07 ticket would write it: only its own file.
ZZ_MODULE = """
from dataclasses import replace

from tests.integration.e2e.acceptance.cases.de import DE_CASE as _BASE

ZZ_CASE = replace(_BASE, code="ZZ")
"""


def collect(*, env: dict[str, str] | None = None, prelude: str = "") -> list[str]:
    """The acceptance test's collected ids, as `pytest --collect-only -q` prints them."""
    script = textwrap.dedent(f"""
        import sys
        import pytest
        {prelude}
        sys.exit(pytest.main(["--collect-only", "-q", "-p", "no:cacheprovider", {ACCEPTANCE!r}]))
    """)
    done = subprocess.run(  # noqa: S603 - our own interpreter, our own script
        [sys.executable, "-c", script],
        cwd=ROOT,
        env={**os.environ, **(env or {})},
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return [line.split("::", 1)[1] for line in done.stdout.splitlines() if "::" in line]


def ids_for(code: str) -> list[str]:
    return [f"{name}[{code}]" for name in STEP_TESTS]


@pytest.fixture
def case_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A directory on the cases package's path: a file written there is a case file. The
    modules imported from it are forgotten afterwards."""
    monkeypatch.setattr(cases, "__path__", [*cases.__path__, str(tmp_path)])
    yield tmp_path
    for module in tmp_path.glob("*.py"):
        sys.modules.pop(f"{cases.__name__}.{module.stem}", None)


@pytest.fixture
def zz_case_file(case_dir: Path) -> Path:
    """`zz.py` dropped next to the case files."""
    (case_dir / "zz.py").write_text(ZZ_MODULE)
    return case_dir


# ---------------------------------------------------------------- AC1: the same ids


def test_ac1_ids_are_the_step_names_by_case_code() -> None:
    collected = collect(env={"ACCEPTANCE_CASES": ""})
    mine = [i for i in collected if i.endswith(("[IN]", "[DE]"))]
    assert sorted(mine) == sorted(ids_for("IN") + ids_for("DE"))
    assert len(mine) == 32


def test_ac1_the_cases_are_in_and_de_sorted_by_code() -> None:
    assert list(cases.discover()) == ["DE", "IN"]
    assert cases.discover()["IN"] is IN_CASE
    assert cases.discover()["DE"] is DE_CASE
    assert [step_of(name) for name in STEP_TESTS] == acceptance.STEPS


# ---------------------------------------------------------------- AC2: a new case file


def test_ac2_discover_picks_up_a_new_case_file(zz_case_file: Path) -> None:
    found = cases.discover()
    assert list(found) == ["DE", "IN", "ZZ"]
    assert found["ZZ"] == replace(DE_CASE, code="ZZ")


def test_ac2_a_new_case_file_runs_every_step_without_editing_the_test(
    zz_case_file: Path,
) -> None:
    prelude = (
        "from tests.integration.e2e.acceptance import cases;"
        f" cases.__path__.append({str(zz_case_file)!r});"
        " cases.CASES = cases.discover()"
    )
    collected = collect(prelude=prelude, env={"ACCEPTANCE_CASES": ""})
    assert [i for i in collected if i.endswith("[ZZ]")] == ids_for("ZZ")
    assert len(collected) == 48


def test_discover_refuses_two_cases_with_one_code(case_dir: Path) -> None:
    (case_dir / "zz_again.py").write_text(
        "from dataclasses import replace\n"
        "from tests.integration.e2e.acceptance.cases.in_ import IN_CASE as _BASE\n"
        "AGAIN = replace(_BASE)\n"
    )
    with pytest.raises(ValueError, match="two cases have the code IN"):
        cases.discover()


@pytest.mark.parametrize(
    ("body", "count"),
    [
        ("X = 1\n", 0),
        (
            "from tests.integration.e2e.acceptance.cases.in_ import IN_CASE\n"
            "from tests.integration.e2e.acceptance.cases.de import DE_CASE\n",
            2,
        ),
    ],
    ids=["none", "two"],
)
def test_discover_wants_exactly_one_public_case_per_module(
    case_dir: Path, body: str, count: int
) -> None:
    (case_dir / f"zz_{uuid.uuid4().hex[:6]}.py").write_text(body)
    with pytest.raises(ValueError, match=f"exactly one public PackCase, found {count}"):
        cases.discover()


# ---------------------------------------------------------------- AC3: ACCEPTANCE_CASES


def test_ac3_select_narrows_to_the_named_cases() -> None:
    every = cases.discover()
    assert list(cases.select(every, "IN")) == ["IN"]
    assert list(cases.select(every, " in , de ")) == ["DE", "IN"]
    assert list(cases.select(every, None)) == ["DE", "IN"]
    assert list(cases.select(every, "")) == ["DE", "IN"]


def test_ac3_an_unknown_case_is_an_error_not_an_empty_run() -> None:
    with pytest.raises(ValueError, match=r"unknown cases \['HK'\]"):
        cases.select(cases.discover(), "IN,HK")


def test_ac3_acceptance_cases_in_runs_only_in() -> None:
    assert collect(env={"ACCEPTANCE_CASES": "IN"}) == ids_for("IN")


# ---------------------------------------------------------------- AC4: step marks


def test_ac4_xfail_becomes_a_strict_xfail_on_that_step_for_that_case_only() -> None:
    gap = replace(IN_CASE, code="ZZ", step_marks={"step_03": xfail("E07-ZZ-1: cost sheet")})
    [mark] = pytest_marks(gap, "step_03")
    assert (mark.name, mark.kwargs) == ("xfail", {"reason": "E07-ZZ-1: cost sheet", "strict": True})
    assert pytest_marks(gap, "step_04") == ()
    assert pytest_marks(IN_CASE, "step_03") == ()


def test_ac4_a_strict_xfail_fails_the_run_once_the_gap_closes(tmp_path: Path) -> None:
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "test_gap.py").write_text(
        textwrap.dedent("""
        from dataclasses import replace

        import pytest

        from tests.integration.e2e.acceptance.cases.in_ import IN_CASE
        from tests.integration.e2e.acceptance.marks import pytest_marks, xfail

        CASE = replace(IN_CASE, code="ZZ", step_marks={"step_03": xfail("E07-ZZ-1: gap")})


        @pytest.mark.parametrize("ok", [pytest.param(False, marks=pytest_marks(CASE, "step_03"))])
        def test_gap_still_open(ok):
            assert ok


        @pytest.mark.parametrize("ok", [pytest.param(True, marks=pytest_marks(CASE, "step_03"))])
        def test_gap_closed(ok):
            assert ok
        """)
    )
    done = subprocess.run(  # noqa: S603 - our own interpreter, our own test file
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rxX", str(tmp_path)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert "1 failed, 1 xfailed" in done.stdout, done.stdout + done.stderr
    assert "[XPASS(strict)] E07-ZZ-1: gap" in done.stdout, done.stdout


def test_ac4_not_required_and_xfail_need_a_reason() -> None:
    assert not_required("no proceeds regime") == NotRequired("no proceeds regime")
    assert xfail("E07-HK-3: TDEC deadline") == XFail("E07-HK-3: TDEC deadline")
    with pytest.raises(ValueError, match="reason"):
        not_required(" ")
    with pytest.raises(ValueError, match="gap"):
        xfail("")


def test_ac4_the_de_case_marks_step_11_not_required_and_the_marks_check_out() -> None:
    assert DE_CASE.step_marks == {
        "step_11": NotRequired("the EU pack has no realisation regime and no export incentive")
    }
    assert IN_CASE.step_marks == {}
    check_step_marks(cases.discover().values(), acceptance.STEPS, acceptance.NOT_REQUIRED_STEPS)


@pytest.mark.parametrize(
    ("case", "problem"),
    [
        (replace(DE_CASE, step_marks={"step_99": xfail("E07-ZZ-1")}), "no step 'step_99'"),
        (
            replace(DE_CASE, step_marks={**DE_CASE.step_marks, "step_05": not_required("x")}),
            "step_05 has no not-required form",
        ),
        (replace(DE_CASE, step_marks={}), r"marked: False, facts: True"),
        (
            replace(IN_CASE, step_marks={"step_11": not_required("x")}),
            r"marked: True, facts: False",
        ),
    ],
    ids=["unknown-step", "no-such-form", "facts-say-not-required", "facts-say-required"],
)
def test_ac4_not_required_only_where_the_step_has_that_form_and_the_facts_agree(
    case: PackCase, problem: str
) -> None:
    with pytest.raises(ValueError, match=problem):
        check_step_marks([case], acceptance.STEPS, acceptance.NOT_REQUIRED_STEPS)


def test_step_of_names_a_step_by_its_test_prefix() -> None:
    assert step_of("test_step_11_irm_ebrc") == "step_11"
    assert step_of("test_step_02b_import_the_open_book") == "step_02b"
    with pytest.raises(ValueError, match="not a step"):
        step_of("test_something_else")


# ---------------------------------------------------------------- the PackCase contract


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"code": "hk"}, "upper-case"),
        ({"realisation": False}, "realisation regime needs its proceeds"),
        ({"evidence_task": True}, "evidence task belongs to a tax treatment"),
        ({"step_marks": {"11": xfail("gap")}}, "step_NN"),
    ],
    ids=["code", "realisation-without-proceeds", "evidence-without-treatment", "mark-key"],
)
def test_pack_case_refuses_inconsistent_facts(changes: dict[str, Any], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        replace(IN_CASE, **changes)


def test_the_new_fields_default_to_todays_behaviour() -> None:
    for case in (IN_CASE, DE_CASE):
        assert case.trade_direction == "export"
        assert case.tax_treatment is UNCHECKED
        assert case.document_languages is UNCHECKED
        assert case.evidence_task is False
        assert case.states_pack_facts is False


PACK: dict[str, Any] = {
    "tax_treatments": [
        {"code": "EXPORT_LUT", "direction": "export", "evidence": {"documents": ["SB"]}},
        {"code": "EXPORT_IGST", "direction": "export", "evidence": None},
        {"code": "IMPORT_IGST", "direction": "import", "evidence": None},
    ],
    "document_languages": [{"document": "CI", "languages": ["en", "hi"]}],
}


@pytest.mark.parametrize(
    ("changes", "problems"),
    [
        ({}, []),
        ({"tax_treatment": "EXPORT_LUT", "evidence_task": True}, []),
        ({"tax_treatment": "EXPORT_IGST"}, []),
        ({"tax_treatment": "EXPORT_LUT"}, ["EXPORT_LUT: evidence expected False"]),
        ({"tax_treatment": "EXPORT_IGST", "evidence_task": True}, ["evidence expected True"]),
        ({"tax_treatment": "IMPORT_IGST"}, ["no export tax treatment IMPORT_IGST"]),
        ({"tax_treatment": None}, ["the pack states export tax treatments"]),
        ({"document_languages": ("hi", "en")}, []),
        ({"document_languages": ("en",)}, ["CI languages ('en', 'hi'), expected ('en',)"]),
    ],
)
def test_pack_facts_the_case_expects_are_checked_against_the_pack(
    changes: dict[str, Any], problems: list[str]
) -> None:
    case = replace(IN_CASE, **changes)
    found = pack_fact_problems(case, PACK)
    assert len(found) == len(problems), found
    for got, want in zip(found, problems, strict=True):
        assert want in got


def test_a_pack_stating_nothing_agrees_with_a_case_expecting_nothing() -> None:
    case = replace(DE_CASE, tax_treatment=None, document_languages=())
    assert case.states_pack_facts is True
    assert pack_fact_problems(case, {"tax_treatments": [], "document_languages": []}) == []


# ---------------------------------------------------------------- the payloads moved out


def former_line() -> dict[str, Any]:
    return {
        "description": "Acetone 99.5% min, 160 kg drums",
        "tariff_code": "29141100",
        "quantity": "16000",
        "quantity_unit": "KGM",
        "value": "20000.00",
    }


def payload(case: PackCase) -> dict[str, Any]:
    line = {k: v for k, v in former_line().items() if k != "tariff_code"}
    return case.declaration.payload(
        shipment_id="s-1",
        type_code=case.declaration_type,
        on=date(2026, 12, 3),
        currency="USD",
        value="20000.00",
        line=line,
    )


FORMER_HEADER = {
    "shipment_id": "s-1",
    "declaration_date": "2026-12-03",
    "currency": "USD",
    "value": "20000.00",
}


def test_the_in_declaration_is_the_former_shipping_bill() -> None:
    body = payload(IN_CASE)
    assert len(body.pop("number")) == 7
    assert body == {
        **FORMER_HEADER,
        "type_code": "SHIPPING_BILL",
        "customs_office": "INNSA1",
        "exchange_rate": "84.10",
        "data": {"sb_type": "drawback", "igst_status": "lut", "lut_arn": "AD2704260012345"},
        "lines": [{**former_line(), "data": {"scheme_code": "19", "rodtep": True,
                                             "drawback_serial_no": "291401"}}],
    }  # fmt: skip


def test_the_de_declaration_is_the_former_export_declaration() -> None:
    body = payload(DE_CASE)
    mrn = body.pop("number")
    assert (mrn[:4], mrn[-2:], len(mrn)) == ("26DE", "E8", 18)
    assert body == {
        **FORMER_HEADER,
        "type_code": "EXPORT_DECLARATION",
        "customs_office": "DE004851",
        "exchange_rate": "0.92",
        "lines": [former_line()],
    }


def test_customs_events_and_copies_are_the_former_ones() -> None:
    assert [(e.kind, e.status) for e in IN_CASE.customs_events] == [
        ("leo", "cleared"),
        ("egm", "completed"),
    ]
    assert [(e.kind, e.status) for e in DE_CASE.customs_events] == [
        ("release", "cleared"),
        ("exit", "completed"),
    ]
    assert IN_CASE.declaration.copy_title == "SHIPPING BILL"
    assert DE_CASE.declaration.copy_title == "EXPORT ACCOMPANYING DOCUMENT"


def test_the_in_certificate_is_the_former_dgft_ebrc_file() -> None:
    assert IN_CASE.proceeds is not None
    file = IN_CASE.proceeds.certificate(
        Certificate(
            invoice_ref="INV/26-27/0001",
            declaration_ref="1234567",
            amount=Decimal("19965.00"),
            currency="USD",
            on=date(2026, 12, 3),
        )
    )
    assert (file.name, file.media_type) == ("ebrc.json", "application/octet-stream")
    [row] = json.loads(file.content)
    number = row.pop("eBRCNumber")
    assert (number[:12], len(number)) == ("SYNB0001234A", 20)
    assert row == {
        "eBRCDate": "03122026", "eBRCStatus": "F", "billNo": "INV/26-27/0001",
        "sbCumInvoiceNumber": "1234567", "sbCumInvoiceDate": None,
        "realisedValueFCC": "19965.00", "currencyCode": "USD", "realizationDt": "03122026",
        "brcUtilStatus": "Available",
    }  # fmt: skip
    assert dict(IN_CASE.proceeds.remittance) == {
        "purpose_code": "P0102",
        "bank_code": "SYNB0001234",
        "branch_code": "1234567",
    }
    assert dict(IN_CASE.proceeds.allocation) == {"port_code": "INNSA1"}
    assert IN_CASE.proceeds.certified_stage == "ebrc_issued"


def test_the_in_incentives_are_the_former_claims() -> None:
    assert [
        (i.programme, i.expected_amount, dict(i.facts), i.credit_ref) for i in IN_CASE.incentives
    ] == [
        ("RODTEP", "8715.00", {"rodtep_claimed": True}, "SYN-SCRIP-1"),
        ("IGST_REFUND", "188244.00", {"egm_filed": True}, "SYN-SCROLL-1"),
    ]
    assert DE_CASE.incentives == ()
    assert DE_CASE.proceeds is None
