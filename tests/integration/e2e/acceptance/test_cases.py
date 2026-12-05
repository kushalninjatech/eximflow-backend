"""The per-country harness of the 13-step acceptance test: discovery of case files, selecting
cases with `ACCEPTANCE_CASES`, step marks (and their check at import), the `PackCase` contract,
the payloads the IN and DE cases build, and the step-7 and step-11 branches no IN/DE run takes
(driven through a fake API). Hermetic: no step runs against the stack; two checks collect the
acceptance test in a subprocess."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import uuid
import warnings
from collections.abc import Iterator
from dataclasses import fields, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from tests.integration.e2e import test_core_v1_acceptance as acceptance
from tests.integration.e2e.acceptance import cases
from tests.integration.e2e.acceptance.case import (
    CERTIFICATES,
    INVOICE_TAX_GAP,
    REMITTANCES,
    UNCHECKED,
    Certificate,
    ChecklistItem,
    CiChecks,
    ExtraFiling,
    Filing,
    Incentive,
    OpenBookStage,
    PackCase,
    PackFacts,
    Proceeds,
    ReceivedDocument,
    RecordedStage,
    pack_fact_problems,
)
from tests.integration.e2e.acceptance.cases.de import DE_CASE
from tests.integration.e2e.acceptance.cases.in_ import IN_CASE, dgft_ebrc_file
from tests.integration.e2e.acceptance.marks import (
    NotRequired,
    StepSkipsLaterSteps,
    XFail,
    check_step_marks,
    dependents,
    not_required,
    pytest_marks,
    step_of,
    xfail,
)

pytest_plugins = ["pytester"]

ROOT = Path(__file__).resolve().parents[4]
ACCEPTANCE = "tests/integration/e2e/test_core_v1_acceptance.py"
# The 16 steps the test had before the harness (their ids must not change), and step 10c.
FORMER_STEP_TESTS = (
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
STEP_10C = "test_step_10c_the_invoice_carries_its_tax_treatment_and_proof_of_export_task"
STEP_TESTS = (*FORMER_STEP_TESTS[:13], STEP_10C, *FORMER_STEP_TESTS[13:])

# A synthetic third country, written as an E07 ticket would write it: only its own file.
ZZ_MODULE = """
from dataclasses import replace

from tests.integration.e2e.acceptance.cases.de import DE_CASE as _BASE

ZZ_CASE = replace(_BASE, code="ZZ")
"""


def collect(prelude: str, env: dict[str, str]) -> tuple[int, list[str], str]:
    """Collect the acceptance test in a fresh interpreter after `prelude` ran: the exit code,
    the collected ids and the whole output."""
    script = textwrap.dedent(f"""
        import os, sys
        import pytest
        {prelude}
        sys.exit(pytest.main(["--collect-only", "-q", "-p", "no:cacheprovider", {ACCEPTANCE!r}]))
    """)
    done = subprocess.run(  # noqa: S603 - our own interpreter, our own script
        [sys.executable, "-c", script],
        cwd=ROOT,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    ids = [line.split("::", 1)[1] for line in done.stdout.splitlines() if "::" in line]
    return done.returncode, ids, done.stdout + done.stderr


def ids_for(code: str, names: tuple[str, ...] = STEP_TESTS) -> list[str]:
    return [f"{name}[{code}]" for name in names]


def parametrised_ids(test_name: str) -> list[str]:
    """The ids the acceptance module gives one step (its `journey` parametrisation)."""
    [mark] = [m for m in getattr(acceptance, test_name).pytestmark if m.name == "parametrize"]
    return [param.id for param in mark.args[1]]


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


def test_ac1_every_step_is_parametrised_by_case_code_with_the_former_names() -> None:
    steps = sorted(n for n in dir(acceptance) if n.startswith("test_step_"))
    assert steps == sorted(STEP_TESTS)
    assert set(FORMER_STEP_TESTS) <= set(steps)  # the former ids, unchanged
    for name in STEP_TESTS:
        assert parametrised_ids(name) == list(cases.CASES), name


def test_ac1_the_cases_are_in_and_de_sorted_by_code() -> None:
    found = cases.discover()
    assert {"DE", "IN"} <= set(found)  # every country adds its own case
    assert list(found) == sorted(found)
    assert cases.discover()["IN"] is IN_CASE
    assert cases.discover()["DE"] is DE_CASE
    assert list(acceptance.STEP_NEEDS) == [step_of(name) for name in STEP_TESTS]


# ---------------------------------------------------------------- AC2 + AC3: case files, selection


def test_ac2_discover_picks_up_a_new_case_file(zz_case_file: Path) -> None:
    found = cases.discover()
    assert {"DE", "IN", "ZZ"} <= set(found)
    assert list(found) == sorted(found)
    assert found["ZZ"] == replace(DE_CASE, code="ZZ")


def test_ac2_ac3_a_new_case_file_runs_every_step_and_acceptance_cases_selects(
    zz_case_file: Path,
) -> None:
    """`zz.py` on the package path, `ACCEPTANCE_CASES=IN,ZZ`: every step for IN and ZZ, none
    for DE, with no edit to the test. (The package reads the variable when first imported,
    before the extra path exists, so the prelude sets it and redoes that last line.)"""
    prelude = (
        "from tests.integration.e2e.acceptance import cases;"
        f" cases.__path__.append({str(zz_case_file)!r});"
        " os.environ[cases.ENV] = 'IN,ZZ';"
        " cases.CASES = cases.select(cases.discover(), os.environ.get(cases.ENV))"
    )
    code, ids, output = collect(prelude, {"ACCEPTANCE_CASES": ""})
    assert code == 0, output
    assert ids == ids_for("IN") + ids_for("ZZ"), output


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


def test_ac3_select_narrows_to_the_named_cases() -> None:
    every = cases.discover()
    assert list(cases.select(every, "IN")) == ["IN"]
    assert list(cases.select(every, " in , de ")) == ["DE", "IN"]
    assert list(cases.select(every, None)) == list(every)
    assert list(cases.select(every, "")) == list(every)


def test_ac3_an_unknown_case_is_an_error_not_an_empty_run() -> None:
    with pytest.raises(ValueError, match=r"unknown cases \['HK'\]"):
        cases.select(cases.discover(), "IN,HK")


# ---------------------------------------------------------------- AC4: step marks


def test_ac4_xfail_becomes_a_strict_xfail_on_that_step_for_that_case_only() -> None:
    gap = replace(IN_CASE, code="ZZ", step_marks={"step_03": xfail("E07-ZZ-1: cost sheet")})
    [mark] = pytest_marks(gap, "step_03")
    assert (mark.name, mark.kwargs) == ("xfail", {"reason": "E07-ZZ-1: cost sheet", "strict": True})
    assert pytest_marks(gap, "step_04") == ()
    assert pytest_marks(IN_CASE, "step_03") == ()


def test_ac4_a_strict_xfail_fails_the_run_once_the_gap_closes(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        test_gap="""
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
        """
    )
    pytester.makeini("[pytest]\nasyncio_default_fixture_loop_scope = function\n")
    result = pytester.runpytest_inprocess("-p", "no:cacheprovider", "-rxX")
    result.assert_outcomes(failed=1, xfailed=1)
    result.stdout.fnmatch_lines(["*XPASS(strict)*E07-ZZ-1: gap*"])


@pytest.mark.parametrize(
    "gap_id", ["E07-HK-3: TDEC deadline", "E06-#53/#60 CI tax treatment", "#155: harness", "G5"]
)
def test_ac4_xfail_takes_a_ticket_or_gap_reference(gap_id: str) -> None:
    assert xfail(gap_id) == XFail(gap_id)


@pytest.mark.parametrize("gap_id", ["", "gap", "tax treatment (#53)", "E7-HK-3: x", "#53x"])
def test_ac4_xfail_refuses_a_reason_without_a_reference(gap_id: str) -> None:
    with pytest.raises(ValueError, match="ticket or gap reference"):
        xfail(gap_id)


def test_ac4_not_required_needs_a_reason() -> None:
    assert not_required("no proceeds regime") == NotRequired("no proceeds regime")
    with pytest.raises(ValueError, match="reason"):
        not_required(" ")


def test_ac4_the_de_case_marks_step_11_not_required_and_the_marks_check_out() -> None:
    assert DE_CASE.step_marks == {
        "step_11": NotRequired("the EU pack has no realisation regime and no export incentive")
    }
    assert IN_CASE.step_marks == {}
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        check_step_marks(
            cases.discover().values(), acceptance.STEP_NEEDS, acceptance.NOT_REQUIRED_STEPS
        )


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
        check_step_marks([case], acceptance.STEP_NEEDS, acceptance.NOT_REQUIRED_STEPS)


def test_ac4_a_bad_mark_fails_the_collection_of_the_acceptance_test() -> None:
    """The marks check runs when the test module is imported: a case naming a step that
    doesn't exist stops the run before any step."""
    prelude = (
        "from dataclasses import replace;"
        " from tests.integration.e2e.acceptance import cases;"
        " from tests.integration.e2e.acceptance.cases.de import DE_CASE;"
        " from tests.integration.e2e.acceptance.marks import xfail;"
        " cases.CASES = {'ZZ': replace(DE_CASE, code='ZZ',"
        " step_marks={**DE_CASE.step_marks, 'step_99': xfail('E07-ZZ-1: typo')})}"
    )
    code, ids, output = collect(prelude, {"ACCEPTANCE_CASES": ""})
    assert code != 0
    assert ids == []
    assert "ZZ: no step 'step_99'" in output, output


def test_ac4_an_xfail_on_a_step_others_need_warns_which_steps_it_hides() -> None:
    early = replace(IN_CASE, code="ZZ", step_marks={"step_10": xfail("E07-ZZ-2: invoice")})
    with pytest.warns(StepSkipsLaterSteps, match=r"skips \['step_10b', 'step_10c', 'step_11'"):
        check_step_marks([early], acceptance.STEP_NEEDS, acceptance.NOT_REQUIRED_STEPS)
    leaf = replace(IN_CASE, code="ZZ", step_marks={"step_07b": xfail("E07-ZZ-3: words")})
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        check_step_marks([leaf], acceptance.STEP_NEEDS, acceptance.NOT_REQUIRED_STEPS)


def test_dependents_follow_the_needs_through_every_step() -> None:
    assert dependents("step_02b", acceptance.STEP_NEEDS) == ["step_12"]
    assert dependents("step_11", acceptance.STEP_NEEDS) == ["step_12", "step_13"]
    assert dependents("step_13", acceptance.STEP_NEEDS) == []
    assert len(dependents("step_01", acceptance.STEP_NEEDS)) == len(STEP_TESTS) - 1


def test_step_of_names_a_step_by_its_test_prefix() -> None:
    assert step_of("test_step_11_irm_ebrc") == "step_11"
    assert step_of("test_step_02b_import_the_open_book") == "step_02b"
    with pytest.raises(ValueError, match="not a step"):
        step_of("test_something_else")


# ---------------------------------------------------------------- step 10c: what the invoice carries


def test_every_case_states_its_invoice_checks_and_step_10c_runs_unmarked() -> None:
    assert IN_CASE.ci_checks == CiChecks("EXPORT_LUT", evidence_task=True)
    assert DE_CASE.ci_checks == CiChecks("EXPORT_EXEMPT", evidence_task=True)
    assert INVOICE_TAX_GAP.gap_id.startswith("E06-#53/#60/#69")
    for case in (IN_CASE, DE_CASE):
        assert case.ci_checks.gap is None
        assert pytest_marks(case, "step_10c", case.ci_checks.gap) == ()
    # The invoice-tax work landed (#53, #60, #69): no case's step 10c is marked by default.
    [parametrize] = [m for m in getattr(acceptance, STEP_10C).pytestmark if m.name == "parametrize"]
    for param in parametrize.args[1]:
        assert not param.marks, param.id


def test_a_case_can_still_mark_step_10c_with_the_invoice_tax_gap() -> None:
    gapped = replace(IN_CASE, ci_checks=CiChecks("EXPORT_LUT", evidence_task=True,
                                                 gap=INVOICE_TAX_GAP))  # fmt: skip
    [mark] = pytest_marks(gapped, "step_10c", gapped.ci_checks.gap)
    assert mark.kwargs == {"reason": INVOICE_TAX_GAP.gap_id, "strict": True}


def test_a_case_with_the_invoice_tax_gap_closed_runs_step_10c_unmarked() -> None:
    done = replace(IN_CASE, ci_checks=CiChecks("EXPORT_LUT", evidence_task=True, gap=None))
    assert pytest_marks(done, "step_10c", done.ci_checks.gap) == ()


# ---------------------------------------------------------------- the PackCase contract


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"code": "hk"}, "upper-case"),
        ({"realisation": False}, "realisation regime needs its proceeds"),
        ({"ci_checks": CiChecks(None, evidence_task=True)}, "evidence task belongs"),
        ({"pack_facts": PackFacts(treatment_evidence=True)}, "treatment evidence belongs"),
        ({"step_marks": {"11": xfail("#155")}}, "step_NN"),
        (
            {"advance_filings": (Filing("SDS", "filed by someone"),)},
            "a checklist code is handled twice",
        ),
    ],
    ids=[
        "code",
        "realisation-without-proceeds",
        "evidence-task-without-treatment",
        "pack-evidence-without-treatment",
        "mark-key",
        "code-handled-twice",
    ],
)
def test_pack_case_refuses_inconsistent_facts(changes: dict[str, Any], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        replace(IN_CASE, **changes)


def test_the_optional_fields_default_to_todays_behaviour() -> None:
    for case in (IN_CASE, DE_CASE):
        assert case.trade_direction == "export"
        assert case.pack_facts == PackFacts()
        assert case.pack_facts.tax_treatment is UNCHECKED
        assert case.pack_facts.ci_languages is UNCHECKED
        assert case.pack_facts.stated is False
        assert case.extra_filings == ()


PACK: dict[str, Any] = {
    "tax_treatments": [
        {"code": "EXPORT_LUT", "direction": "export", "evidence": {"documents": ["SB"]}},
        {"code": "EXPORT_IGST", "direction": "export", "evidence": None},
        {"code": "IMPORT_IGST", "direction": "import", "evidence": None},
    ],
    "document_languages": [{"document": "CI", "languages": ["en", "hi"]}],
}


@pytest.mark.parametrize(
    ("facts", "problems"),
    [
        (PackFacts(), []),
        (PackFacts(tax_treatment="EXPORT_LUT", treatment_evidence=True), []),
        (PackFacts(tax_treatment="EXPORT_IGST"), []),
        (PackFacts(tax_treatment="EXPORT_LUT"), ["EXPORT_LUT: evidence expected False"]),
        (
            PackFacts(tax_treatment="EXPORT_IGST", treatment_evidence=True),
            ["evidence expected True"],
        ),
        (PackFacts(tax_treatment="IMPORT_IGST"), ["no export tax treatment IMPORT_IGST"]),
        (PackFacts(tax_treatment=None), ["the pack states export tax treatments"]),
        (PackFacts(ci_languages=("hi", "en")), []),
        (PackFacts(ci_languages=("en",)), ["CI languages ('en', 'hi'), expected ('en',)"]),
    ],
)
def test_pack_facts_the_case_expects_are_checked_against_the_pack(
    facts: PackFacts, problems: list[str]
) -> None:
    found = pack_fact_problems(replace(IN_CASE, pack_facts=facts), PACK)
    assert len(found) == len(problems), found
    for got, want in zip(found, problems, strict=True):
        assert want in got


def test_a_pack_stating_nothing_agrees_with_a_case_expecting_nothing() -> None:
    case = replace(DE_CASE, pack_facts=PackFacts(tax_treatment=None, ci_languages=()))
    assert case.pack_facts.stated is True
    assert pack_fact_problems(case, {"tax_treatments": [], "document_languages": []}) == []


# ---------------------------------------------------------------- steps 7 and 11 through a fake API


class FakeClient:
    """The raw HTTP client: only step 11's certificate refusal posts through it."""

    def __init__(self, api: FakeApi) -> None:
        self.api = api

    async def post(self, url: str, **_: Any) -> httpx.Response:
        status, data = self.api.respond("POST", url.removeprefix(acceptance.API), None)
        return httpx.Response(status, json=data)


class FakeApi:
    """Answers what steps 7 and 11 ask the way the API does for the case, and records every
    call as (method, path)."""

    def __init__(
        self, case: PackCase, missing: list[str] | None = None, *, stall: bool = False
    ) -> None:
        self.case = case
        self.missing = missing or []
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[Any] = []
        self.certified = False
        self.client = FakeClient(self)
        # The stage each realisation record reached by a person recording it; `stall`: the
        # record stays at its stage whatever is recorded. `if_match`: version sent per path.
        self.stages: dict[str, str] = {}
        self.stall = stall
        self.if_match: dict[str, int] = {}

    def respond(self, method: str, url: str, body: Any) -> tuple[int, Any]:
        path = url.split("?", 1)[0]
        self.calls.append((method, path))
        self.bodies.append(body)
        proceeds = self.case.proceeds
        remittances = proceeds.remittances if proceeds else REMITTANCES
        certificates = proceeds.certificates if proceeds else CERTIFICATES
        n = len(self.calls)
        if method == "GET" and path.startswith("/customs-declarations/"):
            return 200, {"number": "D-1", "declaration_date": "2026-12-03"}
        if method == "POST" and path == remittances:
            if proceeds is None or proceeds.remittance is None:
                return 422, {"details": {"code": "remittances_not_in_pack"}}
            return 201, {"id": f"r{n}", "version": 1}
        if method == "POST" and path.startswith(remittances) and path.endswith("/allocations"):
            return 200, {"status": "allocated"}
        if method == "POST" and path == certificates:
            if proceeds is None or proceeds.certificate is None:
                return 422, {"details": {"code": "certificates_not_in_pack"}}
            self.certified = True
            return 201, {"matched": 1, "unmatched": 0, "created": [{"id": "cert-1"}]}
        if method == "GET" and path == "/realisations":
            if proceeds is None:
                return 200, {"items": []}
            return 200, {"items": [self.realisation(rid) for rid in ("re-1", "re-2")]}
        if method == "POST" and path.startswith("/realisations/") and path.endswith("/stages"):
            assert proceeds is not None
            rid = path.split("/")[2]
            if not self.stall:
                self.stages[rid] = body["stage"]
            return 200, self.realisation(rid)
        if method == "POST" and path == "/incentives":
            return 201, {"id": f"c-{body['programme_code']}", "version": 1, "status": "eligible",
                         "expected_amount": body["expected_amount"]}  # fmt: skip
        if method == "GET" and path == "/incentives":
            return 200, {"items": []}
        if method == "PATCH" and path.startswith("/incentives/"):
            return 200, {"status": body["status"], "version": 2}
        if method == "POST" and path.endswith("/transitions"):
            return 409, {"details": {"missing": self.missing}}
        if method == "POST" and path == "/documents":
            return 201, {"id": f"doc-{n}"}
        if method == "POST" and (path.endswith("/finalize") or path.endswith("/waive")):
            return 200, {}
        raise AssertionError(f"the fake API has no answer for {method} {url}")

    def realisation(self, rid: str) -> dict[str, Any]:
        """One of the shipment's two realisation records (advance and balance), as the register
        lists it: complete once certified or once its last recorded stage is reached."""
        proceeds = self.case.proceeds
        assert proceeds is not None
        stage = self.stages.get(rid)
        last = proceeds.recorded_stages[-1].stage if proceeds.recorded_stages else None
        if self.certified:
            status, current = "complete", proceeds.certified_stage
        elif stage is not None:
            status, current = ("complete" if stage == last else "open"), stage
        else:
            status, current = "open", "irm"
        return {"id": rid, "version": 2 if stage else 1, "declaration_ref": "D-1",
                "status": status, "current_stage": current}  # fmt: skip

    async def call(
        self, method: str, url: str, body: Any = None, *, as_: str = "owner", code: int = 200,
        version: int | None = None, params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:  # fmt: skip
        if version is not None:
            self.if_match[url] = version
        status, data = self.respond(method, url, body)
        assert status == code, (method, url, status, data)
        return data

    async def get(self, url: str, *, as_: str = "owner", **params: Any) -> Any:
        return await self.call("GET", url, as_=as_, params=params)

    async def post(self, url: str, body: Any = None, *, as_: str = "owner", **kw: Any) -> Any:
        return await self.call("POST", url, {} if body is None else body, as_=as_, **kw)

    async def patch(self, url: str, body: Any, *, as_: str = "owner", **kw: Any) -> Any:
        return await self.call("PATCH", url, body, as_=as_, **kw)

    async def raw(self, method: str, url: str, body: Any = None, **_: Any) -> httpx.Response:
        status, data = self.respond(method, url, body)
        return httpx.Response(status, json=data)

    async def upload(
        self, url: str, name: str, data: bytes, media: str, form: dict[str, str] | None = None,
        *, as_: str = "owner", code: int = 201, method: str = "POST",
    ) -> Any:  # fmt: skip
        return await self.call(method, url, {"file": name, **(form or {})}, as_=as_, code=code)


def journey(case: PackCase) -> acceptance.Journey:
    return acceptance.Journey(
        case=case,
        org="org_zz",
        subjects={role: role for role in acceptance.ROLES},
        sessions=cast(Any, None),
        ids={"shipment": "s-1", "declaration": "d-1", "invoice": "i-1", "invoice_ref": "INV-1",
             "advance_payment": "p-1", "balance_payment": "p-2", "buyer": "b-1"},
    )  # fmt: skip


NO_REGIME_PACK: dict[str, Any] = {"realisation": None, "remittance": None}
DRAWBACK = Incentive("DRAWBACK", "1200.00", {"drawback_claimed": True}, "SYN-DBK-1")


async def test_step_11_with_incentives_and_no_realisation_regime() -> None:
    """A country that pays an incentive but tracks no proceeds: the remittance and certificate
    screens refuse, the claim is made, the early close names only the claim, it is credited."""
    case = replace(DE_CASE, code="ZZ", incentives=(DRAWBACK,), step_marks={})
    fake = FakeApi(case, missing=["incentive_claims"])
    j = journey(case)
    await acceptance.realise_and_claim(cast(acceptance.Api, fake), j, NO_REGIME_PACK)
    assert fake.calls == [
        ("GET", "/customs-declarations/d-1"),
        ("POST", REMITTANCES),  # refused: no regime
        ("POST", CERTIFICATES),  # refused: no regime
        ("GET", "/realisations"),
        ("POST", "/incentives"),
        ("POST", "/shipments/s-1/transitions"),  # the early close, refused
        ("PATCH", "/incentives/c-DRAWBACK"),
        ("PATCH", "/incentives/c-DRAWBACK"),
    ]
    claim = fake.bodies[4]
    assert (claim["programme_code"], claim["currency"], claim["declaration_data"]) == (
        "DRAWBACK",
        "EUR",
        {**acceptance.DECLARATION_FACTS, "drawback_claimed": True},
    )
    assert fake.bodies[-1]["scrip_ref"] == "SYN-DBK-1"
    assert set(j.records) == {"incentive_DRAWBACK"}


async def test_step_11_with_a_realisation_regime_and_no_incentives() -> None:
    """A country that tracks proceeds but pays no incentive: both remittances mapped (through the
    case's endpoints), nothing to claim, the early close names only the certificate, the
    certificate is matched."""
    assert IN_CASE.proceeds is not None
    proceeds = replace(IN_CASE.proceeds, remittances="/zz-remittances",
                       certificates="/zz-certificates/import")  # fmt: skip
    case = replace(IN_CASE, code="ZZ", proceeds=proceeds, incentives=())
    fake = FakeApi(case, missing=["realisation_certificate"])
    j = journey(case)
    await acceptance.realise_and_claim(cast(acceptance.Api, fake), j, {})
    assert fake.calls == [
        ("GET", "/customs-declarations/d-1"),
        ("POST", "/zz-remittances"),
        ("POST", "/zz-remittances/r2/allocations"),
        ("POST", "/zz-remittances"),
        ("POST", "/zz-remittances/r4/allocations"),
        ("GET", "/realisations"),
        ("GET", "/incentives"),  # nothing to claim
        ("POST", "/shipments/s-1/transitions"),
        ("POST", "/zz-certificates/import"),
        ("GET", "/realisations"),
    ]
    assert {k: v for k, v in fake.bodies[1].items() if k in proceeds.remittance} == dict(
        proceeds.remittance
    )
    assert set(j.records) == {"irm_advance_payment", "irm_balance_payment", "ebrc"}


async def test_step_11_early_close_must_name_each_case_blocker() -> None:
    case = replace(IN_CASE, code="ZZ", incentives=(DRAWBACK,))
    fake = FakeApi(case, missing=["incentive_claims"])  # the certificate isn't named
    with pytest.raises(AssertionError):
        await acceptance.realise_and_claim(cast(acceptance.Api, fake), journey(case), {})


async def zatca_clearance(item: ChecklistItem) -> None:
    """A government step the exporter makes: here, recorded by waiving with its reference."""
    await item.api.call("POST", f"/shipments/{item.shipment_id}/requirements/{item.code}/waive",
                        {"reason": f"cleared, ref ZZ-{item.case.code}"}, as_="operations")  # fmt: skip
    item.documents[item.code.lower()] = "clearance-1"


async def test_step_7_works_through_each_checklist_code_the_case_covers() -> None:
    case = replace(
        DE_CASE, code="ZZ",
        supplier_documents=(ReceivedDocument("SDS", "SAFETY DATA SHEET"),),
        advance_filings=(Filing("ISF", "filed by the importer"),),
        extra_filings=(ExtraFiling("ZATCA", zatca_clearance),),
    )  # fmt: skip
    fake = FakeApi(case)
    j = journey(case)
    await acceptance.work_through_outstanding(
        cast(acceptance.Api, fake), j, ["SDS", "ISF", "ZATCA"]
    )
    assert fake.calls == [
        ("POST", "/documents"),
        ("POST", "/documents/doc-1/finalize"),
        ("POST", "/shipments/s-1/requirements/ISF/waive"),
        ("POST", "/shipments/s-1/requirements/ZATCA/waive"),
    ]
    assert fake.bodies[2] == {"reason": "filed by the importer"}
    assert fake.bodies[3] == {"reason": "cleared, ref ZZ-ZZ"}
    assert j.documents == {"sds": "doc-1", "zatca": "clearance-1"}


async def test_step_7_fails_on_a_checklist_code_the_case_covers_nowhere() -> None:
    fake = FakeApi(DE_CASE)
    with pytest.raises(
        pytest.fail.Exception, match="case DE: the shipment's checklist asks for EEI"
    ):
        await acceptance.work_through_outstanding(cast(acceptance.Api, fake), journey(DE_CASE),
                                                  ["SDS", "EEI"])  # fmt: skip
    assert fake.calls[-1] == ("POST", "/documents/doc-1/finalize")  # SDS done, EEI not


def test_a_declaration_without_office_or_customs_rate_leaves_them_out() -> None:
    tdec = replace(DE_CASE.declaration, customs_office=None, exchange_rate=None)
    body = payload(replace(DE_CASE, declaration=tdec))
    assert "customs_office" not in body
    assert "exchange_rate" not in body
    assert body["lines"] == [former_line()]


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


# ---------------------------------------------------------------- proceeds: each country's own process

# South Africa's exchange control (ADR 0331) as a case states it: no remittance messages, no
# certificate; a person records the authorised dealer's reference on each record.
ZA_PROCEEDS = Proceeds(
    open_book=OpenBookStage("Export proceeds received", "proceeds_received"),
    recorded_stages=(RecordedStage("proceeds_sold_or_cfc", "SYN-AD-ZA"),),
    certified_stage="proceeds_sold_or_cfc",
)
ZA_SHAPED = replace(IN_CASE, code="ZZ", proceeds=ZA_PROCEEDS, incentives=())


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"allocation": {"port_code": "X"}}, "allocation fields need a remittance"),
        ({"recorded_stages": ()}, "proceeds need evidence"),
        (
            {"recorded_stages": (RecordedStage("other_stage", "R"),)},
            "the last recorded stage is the certified stage",
        ),
        (
            {
                "recorded_stages": (
                    RecordedStage("proceeds_received", "R"),
                    RecordedStage("proceeds_sold_or_cfc", "R"),
                )
            },
            "the open-book stage is not recorded again",
        ),
        (
            {
                "recorded_stages": (
                    RecordedStage("proceeds_sold_or_cfc", "R"),
                    RecordedStage("proceeds_sold_or_cfc", "R"),
                )
            },
            "recorded twice",
        ),
    ],
    ids=[
        "allocation-without-remittance",
        "no-evidence",
        "last-stage-not-certified",
        "open-book-stage-recorded",
        "stage-recorded-twice",
    ],
)
def test_proceeds_refuses_inconsistent_evidence(changes: dict[str, Any], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        replace(ZA_PROCEEDS, **changes)


def test_proceeds_with_a_certificate_need_no_recorded_stage() -> None:
    assert IN_CASE.proceeds is not None
    without_remittance = replace(IN_CASE.proceeds, remittance=None, allocation={})
    assert without_remittance.recorded_stages == ()
    assert replace(IN_CASE.proceeds, certificate=None, recorded_stages=(
        RecordedStage("ebrc_issued", "SYN-BRC"),)).certified_stage == "ebrc_issued"  # fmt: skip


def test_the_in_proceeds_add_only_the_open_book_stage() -> None:
    proceeds = IN_CASE.proceeds
    assert proceeds is not None
    assert proceeds.open_book == OpenBookStage(
        "Bank advice", "bank_advice", reference_prefix="FIRA"
    )
    assert dict(proceeds.remittance or {}) == {
        "purpose_code": "P0102",
        "bank_code": "SYNB0001234",
        "branch_code": "1234567",
    }
    assert dict(proceeds.allocation) == {"port_code": "INNSA1"}
    assert proceeds.certificate is dgft_ebrc_file
    assert proceeds.certified_stage == "ebrc_issued"
    assert proceeds.recorded_stages == ()
    assert (proceeds.close_blocker, proceeds.remittances, proceeds.certificates) == (
        "realisation_certificate",
        REMITTANCES,
        CERTIFICATES,
    )


def former_open_book_row(code: str) -> dict[str, str]:
    """Step 2b's realisation row as the step wrote it inline before #506."""
    return {"invoice_number": f"OB-INV-{code}-1", "realised_amount": "1000.00",
            "realised_on": acceptance.day_first(-5), "payment_reference": f"SWIFT-{code}-OB1",
            "realisation_stage": "Bank advice", "stage_reference": f"FIRA-{code}-OB1",
            "stage_date": acceptance.day_first(-4), "declaration_number": "7712345",
            "declaration_date": acceptance.day_first(-13)}  # fmt: skip


@pytest.mark.parametrize(
    ("case", "row", "stage"),
    [
        (IN_CASE, former_open_book_row("IN"), "bank_advice"),
        (DE_CASE, former_open_book_row("DE"), None),
        (
            ZA_SHAPED,
            {k: v for k, v in former_open_book_row("ZZ").items() if k != "stage_reference"}
            | {"realisation_stage": "Export proceeds received"},
            "proceeds_received",
        ),
    ],
    ids=["IN", "DE", "ZA-shaped"],
)
def test_step_02b_open_book_row_comes_from_the_case(
    case: PackCase, row: dict[str, str], stage: str | None
) -> None:
    got, expected_stage = acceptance.open_book_realisation(case)
    assert got == row
    assert list(got) == list(row)  # the same columns, in the same order
    assert expected_stage == stage


async def test_step_11_with_recorded_stages_and_no_remittance_or_certificate() -> None:
    """A country whose proceeds a person evidences stage by stage (South Africa's authorised
    dealer reference): the remittance endpoint refuses, the payment match's records carry the
    declaration, the early close names the realisation, each record gets the stage with its own
    reference, the certificate import refuses, and every record is complete."""
    fake = FakeApi(ZA_SHAPED, missing=["realisation_certificate"])
    j = journey(ZA_SHAPED)
    await acceptance.realise_and_claim(cast(acceptance.Api, fake), j, {})
    assert fake.calls == [
        ("GET", "/customs-declarations/d-1"),
        ("POST", REMITTANCES),  # refused: no remittance messages
        ("GET", "/realisations"),  # the payment match's records, declaration checked
        ("GET", "/incentives"),  # nothing to claim
        ("POST", "/shipments/s-1/transitions"),  # the early close, refused
        ("GET", "/realisations"),  # the records to record the stage on
        ("POST", "/realisations/re-1/stages"),
        ("POST", "/realisations/re-2/stages"),
        ("POST", CERTIFICATES),  # refused: no certificate (raw client)
        ("GET", "/realisations"),  # every record complete at the certified stage
    ]
    assert fake.bodies[6] == {"stage": "proceeds_sold_or_cfc", "reference": "SYN-AD-ZA-1"}
    assert fake.bodies[7] == {"stage": "proceeds_sold_or_cfc", "reference": "SYN-AD-ZA-2"}
    assert fake.if_match == {"/realisations/re-1/stages": 1, "/realisations/re-2/stages": 1}
    assert {fake.realisation(r)["status"] for r in ("re-1", "re-2")} == {"complete"}
    assert j.records == {
        "realisation_1": ("realisation_record", "re-1"),
        "realisation_2": ("realisation_record", "re-2"),
    }


async def test_step_11_recorded_stages_early_close_must_name_the_realisation() -> None:
    fake = FakeApi(ZA_SHAPED, missing=["incentive_claims"])  # the realisation isn't named
    with pytest.raises(AssertionError):
        await acceptance.realise_and_claim(cast(acceptance.Api, fake), journey(ZA_SHAPED), {})
    assert ("POST", "/realisations/re-1/stages") not in fake.calls


async def test_step_11_a_stage_not_reached_fails_the_step() -> None:
    fake = FakeApi(ZA_SHAPED, missing=["realisation_certificate"], stall=True)
    with pytest.raises(AssertionError, match="proceeds_sold_or_cfc"):
        await acceptance.realise_and_claim(cast(acceptance.Api, fake), journey(ZA_SHAPED), {})
    assert fake.calls[-1] == ("POST", "/realisations/re-1/stages")


def test_the_readme_documents_every_proceeds_field() -> None:
    readme = (Path(__file__).parent / "README.md").read_text()
    for cls in (Proceeds, OpenBookStage, RecordedStage):
        assert f"`{cls.__name__}" in readme, cls.__name__
        for f in fields(cls):
            assert f"`{f.name}`" in readme, f"{cls.__name__}.{f.name}"
    follow_ups = readme.split("## Known follow-ups", 1)[1]
    assert "Bank advice" not in follow_ups
